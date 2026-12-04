#!/usr/bin/env python3
"""Lọc các đối tượng theo loại từ kết quả kustomize (stdin -> stdout)."""
import sys
import yaml

kinds = set(sys.argv[1].split(","))
yaml.safe_dump_all([d for d in yaml.safe_load_all(sys.stdin) if d and d["kind"] in kinds], sys.stdout, allow_unicode=True)
