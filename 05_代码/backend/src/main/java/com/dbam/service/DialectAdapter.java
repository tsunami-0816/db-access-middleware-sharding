package com.dbam.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Oracle → MySQL 方言适配（D-32~D-37 · L4）。顺序固定：
 * ① 剥离 HINT 注释 → ② 终扫拒绝（CONNECT BY / PIVOT / (+) 等 → unsupported）→
 * ③ R1 ROWNUM→LIMIT ④ R2 NVL→IFNULL ⑤ R3 DATE 精度归一 ⑥ R4 a‖b→CONCAT ⑦ R5 SYSDATE→NOW()
 * → ⑧ 再终扫；拿不准就拒绝（SQL_400_DIALECT_UNSUPPORTED，拒绝也是通过）。
 * 说明：规则层转换，不连真实 Oracle，不覆盖全部 Oracle 语法（基线诚实边界）。
 * 5.5 独立评审 P2-2 返修：① ROWNUM 绑定变量 → LIMIT ?（ROWNUM &lt; ? 拿不准→拒绝）；多层子查询只改最外层并 WARN；残留在最外层的 ROWNUM → 拒绝；
 * ② TO_DATE 只认两参且格式串为 yyyy-mm-dd，三参 / 其它格式串 → 拒绝；
 * ③ 多段 ‖/|| 串联逐段包裹为 CONCAT(CONCAT(a,b),c)，U+2016 ‖ 与 ASCII || 同样处理。
 */
@Service
public class DialectAdapter {
    private static final Logger log = LoggerFactory.getLogger(DialectAdapter.class);

    private static final Pattern HINT = Pattern.compile("^\\s*(/\\*\\s*HINT:.*?\\*/)", Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
    private static final Pattern STRING_LITERAL = Pattern.compile("'(?:[^']|'')*'");
    private static final Pattern NVL = Pattern.compile("(?i)\\bNVL\\s*\\(");
    private static final Pattern TRUNC_SYSDATE = Pattern.compile("(?i)\\bTRUNC\\s*\\(\\s*SYSDATE\\s*\\)");
    private static final Pattern SYSTIMESTAMP = Pattern.compile("(?i)\\bSYSTIMESTAMP\\b");
    private static final Pattern SYSDATE = Pattern.compile("(?i)\\bSYSDATE\\b");
    private static final Pattern ROWNUM_COND = Pattern.compile("(?i)\\bROWNUM\\s*(<=|<|=|>=|>|<>)\\s*(\\?|\\d+)");
    private static final Pattern ROWNUM_WORD = Pattern.compile("(?i)\\bROWNUM\\b");
    private static final Pattern TO_DATE_CALL = Pattern.compile("(?i)\\bTO_DATE\\s*\\(");
    private static final Pattern LITERAL_MASK = Pattern.compile("^§(\\d+)§$");
    private static final String YMD_FMT = "'yyyy-mm-dd'";

    private static final String[][] REJECT_PATTERNS = {
            {"CONNECT_BY", "(?i)\\bCONNECT\\s+BY\\b"},
            {"START_WITH", "(?i)\\bSTART\\s+WITH\\b"},
            {"PIVOT", "(?i)\\bPIVOT\\b"},
            {"UNPIVOT", "(?i)\\bUNPIVOT\\b"},
            {"MODEL", "(?i)\\bMODEL\\b"},
            {"KEEP_DENSE_RANK", "(?i)\\bKEEP\\s*\\(\\s*DENSE_RANK"},
            {"OUTER_JOIN_PLUS", "\\(\\+\\)"},
            {"REGEXP_LIKE", "(?i)\\bREGEXP_LIKE\\b"},
            {"UTL", "(?i)\\bUTL_[A-Z_]+\\b"}
    };

    public static class Result {
        public String original;
        public String translated;
        public List<String> appliedRules = new ArrayList<>();
        public boolean unsupported;
        public List<String> reasons = new ArrayList<>();
    }

    public Result translate(String sql) {
        Result r = new Result();
        r.original = sql;
        if (sql == null || sql.isBlank()) {
            r.unsupported = true;
            r.reasons.add("EMPTY_SQL");
            return r;
        }
        String hint = "";
        String body = sql.trim();
        Matcher hm = HINT.matcher(body);
        if (hm.find()) {
            hint = hm.group(1);
            body = body.substring(hm.end()).trim();
        }
        // ② 终扫（改写前）：Oracle 专有特征 → 直接拒绝，不做任何硬转
        List<String> reasons = scanReject(body);
        if (!reasons.isEmpty()) {
            r.unsupported = true;
            r.translated = null;
            r.reasons = reasons;
            return r;
        }
        // 先掩码字符串字面量（§i§）：所有规则都在掩码文本上做，字面量里的 || / ‖ / SYSDATE / TO_DATE 不动
        List<String> literals = new ArrayList<>();
        String s = maskLiterals(body, literals);

        // ③ R1 ROWNUM → LIMIT
        List<String> ruleReject = new ArrayList<>();
        String afterRow = rewriteRownum(s, ruleReject);
        if (!ruleReject.isEmpty()) {
            return rejected(r, ruleReject);
        }
        if (!afterRow.equals(s)) {
            r.appliedRules.add("ROWNUM_TO_LIMIT");
        }
        s = afterRow;
        // ④ R2 NVL → IFNULL
        if (NVL.matcher(s).find()) {
            s = NVL.matcher(s).replaceAll("IFNULL(");
            r.appliedRules.add("NVL_TO_IFNULL");
        }
        // ⑤ R3 DATE / TIMESTAMP 精度归一（先 TO_DATE，再 TRUNC(SYSDATE)，再 SYSTIMESTAMP）
        String s3 = s;
        boolean r3 = false;
        if (TO_DATE_CALL.matcher(s3).find()) {
            boolean[] changed = {false};
            s3 = rewriteToDate(s3, literals, ruleReject, changed);
            if (!ruleReject.isEmpty()) {
                return rejected(r, ruleReject);
            }
            r3 = r3 || changed[0];
        }
        if (TRUNC_SYSDATE.matcher(s3).find()) {
            s3 = TRUNC_SYSDATE.matcher(s3).replaceAll("DATE(NOW())");
            r3 = true;
        }
        if (SYSTIMESTAMP.matcher(s3).find()) {
            s3 = SYSTIMESTAMP.matcher(s3).replaceAll("NOW(6)");
            r3 = true;
        }
        s = s3;
        if (r3) {
            r.appliedRules.add("DATE_PRECISION");
        }
        // ⑥ R4 a || b → CONCAT(a, b)（多段串联逐段包裹；U+2016 ‖ 同 ASCII ||；字面量已掩码不动）
        String piped = rewritePipes(s);
        if (piped == null) {
            ruleReject.add("PIPE_UNSUPPORTED");
            return rejected(r, ruleReject);
        }
        if (!piped.equals(s)) {
            r.appliedRules.add("CONCAT_PIPE");
            s = piped;
        }
        // ⑦ R5 SYSDATE → NOW()（在掩码文本上做，字面量里的 SYSDATE 不动）
        if (SYSDATE.matcher(s).find()) {
            s = SYSDATE.matcher(s).replaceAll("NOW()");
            r.appliedRules.add("SYSDATE_TO_NOW");
        }
        // 残留管道符（单边 ‖ 之类）→ 拿不准就拒绝
        if (s.contains("||") || s.contains("\u2016")) {
            ruleReject.add("PIPE_RESIDUAL");
            return rejected(r, ruleReject);
        }
        String restored = unmaskLiterals(s, literals);
        // ⑧ 再终扫：改写后仍残留 Oracle 特征 → 拒绝
        List<String> after = scanReject(restored);
        if (!after.isEmpty()) {
            return rejected(r, after);
        }
        restored = restored.replaceAll("\\s+", " ").trim();
        r.translated = hint.isEmpty() ? restored : hint + " " + restored;
        r.unsupported = false;
        return r;
    }

    private static Result rejected(Result r, List<String> reasons) {
        r.unsupported = true;
        r.translated = null;
        r.reasons = new ArrayList<>(reasons);
        r.appliedRules.clear();
        return r;
    }

    /**
     * R1：ROWNUM ≤ N → LIMIT N；ROWNUM &lt; N → LIMIT N-1；ROWNUM ≤ ? → LIMIT ?；
     * 只改最外层（depth==0），子查询里的 ROWNUM 不改只记 WARN；< 绑定变量 / 其它比较符 / 残留 ROWNUM → reject。
     */
    private static String rewriteRownum(String masked, List<String> reject) {
        Matcher m = ROWNUM_COND.matcher(masked);
        StringBuilder sb = new StringBuilder();
        int last = 0;
        int nested = 0;
        while (m.find()) {
            if (depthAt(masked, m.start()) > 0) {
                nested++;
                log.warn("[DIALECT] 子查询内 ROWNUM 不改写（只改最外层）: {}", m.group());
                continue;
            }
            String op = m.group(1);
            String val = m.group(2);
            String limitVal;
            if ("?".equals(val)) {
                if ("<".equals(op)) {
                    reject.add("ROWNUM_BIND_LT");
                    return masked;
                }
                if (!"<=".equals(op)) {
                    reject.add("ROWNUM_UNSUPPORTED_FORM");
                    return masked;
                }
                if (nested == 0) {
                    log.warn("[DIALECT] ROWNUM 绑定变量 → LIMIT ?（D-32 注明口径）");
                }
                limitVal = "?";
            } else {
                if (!"<=".equals(op) && !"<".equals(op)) {
                    reject.add("ROWNUM_UNSUPPORTED_FORM");
                    return masked;
                }
                long n;
                try {
                    n = Long.parseLong(val);
                } catch (NumberFormatException ex) {
                    reject.add("ROWNUM_UNSUPPORTED_FORM");
                    return masked;
                }
                if ("<".equals(op)) {
                    n = Math.max(0, n - 1);
                }
                limitVal = String.valueOf(n);
            }
            int st = m.start();
            st = swallowLeadingConnector(masked, st);
            sb.append(masked, last, st);
            sb.append(" LIMIT ").append(limitVal);
            last = m.end();
        }
        sb.append(masked, last, masked.length());
        String out = sb.toString();
        // 改写后最外层仍残留 ROWNUM（如 ROWNUM = 1 / ROWNUM > 1）→ 拒绝
        Matcher left = ROWNUM_WORD.matcher(out);
        while (left.find()) {
            if (depthAt(out, left.start()) == 0) {
                reject.add("ROWNUM_RESIDUAL");
                return masked;
            }
        }
        return out;
    }

    /** 把紧贴 ROWNUM 前面的 WHERE / AND 连接词一并吞掉（结果形如 「… user_id = 1 LIMIT 10」）。 */
    private static int swallowLeadingConnector(String s, int st) {
        int i = st - 1;
        while (i >= 0 && Character.isWhitespace(s.charAt(i))) {
            i--;
        }
        int wordEnd = i + 1;
        int j = i;
        while (j >= 0 && (Character.isLetter(s.charAt(j)) || s.charAt(j) == '_')) {
            j--;
        }
        String w = s.substring(j + 1, wordEnd).toUpperCase();
        if ("WHERE".equals(w) || "AND".equals(w)) {
            int k = j;
            while (k >= 0 && Character.isWhitespace(s.charAt(k))) {
                k--;
            }
            // 前面还有别的内容时保留一个空格分隔（如 「= 1 LIMIT」 里的空格在 replacement 中自带）
            return k + 1;
        }
        return st;
    }

    /**
     * R3 的 TO_DATE：只接受两参且第二参字面量恰为 'yyyy-mm-dd'（大小写不敏感）→ DATE 字面量（掩码形式）；
     * 三参及以上 → TO_DATE_ARGS；格式串不是 yyyy-mm-dd → TO_DATE_FORMAT；第一参不是字面量 → TO_DATE_ARG_NOT_LITERAL。
     */
    private static String rewriteToDate(String masked, List<String> literals, List<String> reject, boolean[] changed) {
        StringBuilder out = new StringBuilder();
        int from = 0;
        while (true) {
            Matcher m = TO_DATE_CALL.matcher(masked);
            if (!m.find(from)) {
                break;
            }
            int open = masked.indexOf('(', m.start());
            out.append(masked, from, m.start());
            int close = matchParen(masked, open);
            if (close < 0) {
                reject.add("TO_DATE_UNCLOSED");
                return masked;
            }
            List<String> args = splitTopLevel(masked.substring(open + 1, close));
            if (args.size() != 2) {
                reject.add("TO_DATE_ARGS");
                return masked;
            }
            String a0 = args.get(0).trim();
            String a1 = args.get(1).trim();
            String fmt = literalOf(a1, literals);
            if (fmt == null || !YMD_FMT.equalsIgnoreCase(fmt.trim())) {
                reject.add("TO_DATE_FORMAT");
                return masked;
            }
            if (!LITERAL_MASK.matcher(a0.replaceAll("\\s+", "")).matches()) {
                reject.add("TO_DATE_ARG_NOT_LITERAL");
                return masked;
            }
            out.append("DATE ").append(a0);
            changed[0] = true;
            from = close + 1;
        }
        out.append(masked.substring(Math.min(from, masked.length())));
        return out.toString();
    }

    private static String literalOf(String token, List<String> literals) {
        Matcher m = LITERAL_MASK.matcher(token);
        if (!m.matches()) {
            return null;
        }
        int idx = Integer.parseInt(m.group(1));
        return idx >= 0 && idx < literals.size() ? literals.get(idx) : null;
    }

    /** 顶层逗号切分（括号内不算）。 */
    private static List<String> splitTopLevel(String text) {
        List<String> parts = new ArrayList<>();
        int depth = 0;
        int start = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c == '(') {
                depth++;
            } else if (c == ')') {
                depth--;
            } else if (c == ',' && depth == 0) {
                parts.add(text.substring(start, i));
                start = i + 1;
            }
        }
        parts.add(text.substring(start));
        return parts;
    }

    private static int matchParen(String s, int open) {
        int depth = 0;
        for (int i = open; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '(') {
                depth++;
            } else if (c == ')') {
                depth--;
                if (depth == 0) {
                    return i;
                }
            }
        }
        return -1;
    }

    private static int depthAt(String s, int pos) {
        int depth = 0;
        for (int i = 0; i < pos && i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '(') {
                depth++;
            } else if (c == ')') {
                depth--;
            }
        }
        return depth;
    }

    /**
     * R4：把 a ‖ b / a || b 逐段包裹成 CONCAT(a, b)；多段串联自然得到 CONCAT(CONCAT(a, b), c)。
     * 在掩码文本上做（字面量已变成 §i§，不会被当成操作数）；左/右操作数扫描支持 标识符 / 数字 / §i§ / 函数调用（含嵌套括号）。
     * 扫描不出来 → 返回 null（调用方按拿不准拒绝）。
     */
    private static String rewritePipes(String masked) {
        String s = masked.replace("\u2016", "||");
        boolean changed = false;
        int guard = 0;
        while (true) {
            int op = s.indexOf("||");
            if (op < 0) {
                break;
            }
            if (++guard > 64) {
                return null;
            }
            int lStart = leftOperandStart(s, op);
            int rEnd = rightOperandEnd(s, op + 2);
            if (lStart < 0 || rEnd < 0) {
                return null;
            }
            String left = s.substring(lStart, op).trim();
            String right = s.substring(op + 2, rEnd).trim();
            if (left.isEmpty() || right.isEmpty()) {
                return null;
            }
            s = s.substring(0, lStart) + "CONCAT(" + left + ", " + right + ")" + s.substring(rEnd);
            changed = true;
        }
        return changed ? s : masked;
    }

    private static int leftOperandStart(String s, int op) {
        int i = op - 1;
        while (i >= 0 && Character.isWhitespace(s.charAt(i))) {
            i--;
        }
        if (i < 0) {
            return -1;
        }
        if (s.charAt(i) == ')') {
            int depth = 0;
            int j = i;
            for (; j >= 0; j--) {
                char c = s.charAt(j);
                if (c == ')') {
                    depth++;
                } else if (c == '(') {
                    depth--;
                    if (depth == 0) {
                        break;
                    }
                }
            }
            if (depth != 0 || j <= 0) {
                return -1;
            }
            i = j - 1;
            while (i >= 0 && Character.isWhitespace(s.charAt(i))) {
                i--;
            }
        }
        int end = i;
        while (i >= 0 && isIdentChar(s.charAt(i))) {
            i--;
        }
        if (i == end) {
            return -1;
        }
        return i + 1;
    }

    private static int rightOperandEnd(String s, int from) {
        int i = from;
        while (i < s.length() && Character.isWhitespace(s.charAt(i))) {
            i++;
        }
        if (i >= s.length()) {
            return -1;
        }
        char c = s.charAt(i);
        if (c == '§') {
            int e = s.indexOf('§', i + 1);
            return e < 0 ? -1 : e + 1;
        }
        if (Character.isLetter(c) || c == '_') {
            int j = i;
            while (j < s.length() && (isIdentChar(s.charAt(j)))) {
                j++;
            }
            int k = j;
            while (k < s.length() && Character.isWhitespace(s.charAt(k))) {
                k++;
            }
            if (k < s.length() && s.charAt(k) == '(') {
                int close = matchParen(s, k);
                if (close < 0) {
                    return -1;
                }
                j = close + 1;
            }
            return j;
        }
        if (Character.isDigit(c)) {
            int j = i;
            while (j < s.length() && Character.isDigit(s.charAt(j))) {
                j++;
            }
            return j;
        }
        if (c == '(') {
            int close = matchParen(s, i);
            return close < 0 ? -1 : close + 1;
        }
        return -1;
    }

    private static boolean isIdentChar(char c) {
        return Character.isLetterOrDigit(c) || c == '_' || c == '.' || c == '§';
    }

    private static List<String> scanReject(String sql) {
        List<String> reasons = new ArrayList<>();
        String masked = STRING_LITERAL.matcher(sql).replaceAll("''");
        for (String[] pair : REJECT_PATTERNS) {
            if (Pattern.compile(pair[1]).matcher(masked).find()) {
                reasons.add(pair[0]);
            }
        }
        return reasons;
    }

    private static String maskLiterals(String sql, List<String> literals) {
        Matcher m = STRING_LITERAL.matcher(sql);
        StringBuilder sb = new StringBuilder();
        while (m.find()) {
            literals.add(m.group());
            m.appendReplacement(sb, Matcher.quoteReplacement("§" + (literals.size() - 1) + "§"));
        }
        m.appendTail(sb);
        return sb.toString();
    }

    private static String unmaskLiterals(String masked, List<String> literals) {
        String s = masked;
        for (int i = 0; i < literals.size(); i++) {
            s = s.replace("§" + i + "§", literals.get(i));
        }
        return s;
    }

    /** 供调试：返回规则名列表（5 条规则顺序）。 */
    public static List<String> ruleNames() {
        List<String> names = new ArrayList<>();
        names.add("ROWNUM_TO_LIMIT");
        names.add("NVL_TO_IFNULL");
        names.add("DATE_PRECISION");
        names.add("CONCAT_PIPE");
        names.add("SYSDATE_TO_NOW");
        return names;
    }

    public static Map<String, String> ruleTable() {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("ROWNUM_TO_LIMIT", "ROWNUM <= N → LIMIT N；ROWNUM < N → LIMIT N-1；ROWNUM <= ? → LIMIT ?（只改最外层）");
        m.put("NVL_TO_IFNULL", "NVL(a,b) → IFNULL(a,b)");
        m.put("DATE_PRECISION", "TO_DATE('d','yyyy-mm-dd') → DATE 'd'；TRUNC(SYSDATE) → DATE(NOW())；SYSTIMESTAMP → NOW(6)");
        m.put("CONCAT_PIPE", "a || b → CONCAT(a, b)（多段串联逐段包裹；字面量里的 || 不动）");
        m.put("SYSDATE_TO_NOW", "SYSDATE → NOW()");
        return m;
    }
}