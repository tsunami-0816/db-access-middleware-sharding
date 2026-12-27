#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""元数据接口封装。"""
from __future__ import annotations


class MetaApi:
    def __init__(self, client):
        self.client = client

    def tables(self):
        return self.client.get("/api/meta/tables")

    def shards(self):
        return self.client.get("/api/meta/shards")

    def routes(self):
        return self.client.get("/api/meta/routes")