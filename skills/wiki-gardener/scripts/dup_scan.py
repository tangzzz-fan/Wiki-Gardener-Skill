#!/usr/bin/env python3
"""
dup_scan.py — 知识库重复簇检测（零第三方依赖）

基于字符级 2–3 gram TF-IDF（兼容中英文，无需分词）计算库内 Markdown 笔记两两余弦相似度，
输出相似度超过阈值的笔记对与聚簇，供园艺审计的去重协议使用。

用法：
    python3 dup_scan.py <vault路径> [--threshold 0.7] [--json]

排除：00_系统/（系统资产）、90_archive/（已归档）、90_export/（导出产物）。
依赖：仅 Python 3 标准库（无需 pip install）。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

SKIP_DIRS = {"00_系统", "90_archive", "90_export", ".obsidian", ".git", ".trash"}


def collect_notes(vault: Path) -> list[Path]:
    notes = []
    for p in sorted(vault.rglob("*.md")):
        rel = p.relative_to(vault)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        notes.append(p)
    return notes


def read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def extract_char_wb_ngrams(text: str, min_n: int = 2, max_n: int = 3) -> Counter[str]:
    """Extract word-boundary padded character n-grams (matching sklearn char_wb)."""
    counts: Counter[str] = Counter()
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    if not normalized:
        return counts
    for token in normalized.split(" "):
        padded = f" {token} "
        length = len(padded)
        for n in range(min_n, max_n + 1):
            if length < n:
                continue
            for i in range(length - n + 1):
                counts[padded[i : i + n]] += 1
    return counts


def compute_tfidf_vectors(texts: list[str]) -> list[dict[str, float]]:
    """Build L2-normalized TF-IDF sparse vectors with smooth IDF."""
    doc_tfs = [extract_char_wb_ngrams(t) for t in texts]
    n_docs = len(doc_tfs)
    df: Counter[str] = Counter()
    for tf in doc_tfs:
        for term in tf:
            df[term] += 1

    idf = {
        term: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0
        for term, freq in df.items()
    }

    vectors: list[dict[str, float]] = []
    for tf in doc_tfs:
        weights = {term: count * idf[term] for term, count in tf.items()}
        norm = math.sqrt(sum(w * w for w in weights.values()))
        if norm > 0.0:
            vectors.append({term: w / norm for term, w in weights.items()})
        else:
            vectors.append({})
    return vectors


def sparse_cosine(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    return sum(w * vec_b[t] for t, w in vec_a.items() if t in vec_b)


def cluster(pairs: list[tuple[str, str, float]]) -> list[list[str]]:
    """把相似笔记对做并查集聚簇。"""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for a, b, _ in pairs:
        union(a, b)

    groups: dict[str, list[str]] = {}
    for node in parent:
        groups.setdefault(find(node), []).append(node)
    return [sorted(g) for g in groups.values() if len(g) > 1]


def main() -> None:
    ap = argparse.ArgumentParser(description="知识库重复簇检测")
    ap.add_argument("vault", help="知识库根目录")
    ap.add_argument("--threshold", type=float, default=0.7, help="相似度阈值，默认 0.7")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = ap.parse_args()

    vault = Path(args.vault)
    if not vault.is_dir():
        sys.exit(f"路径不存在或不是目录：{vault}")

    notes = collect_notes(vault)
    if len(notes) < 2:
        sys.exit("笔记不足两篇，无需检测。")

    texts = [read_text(p) for p in notes]
    labels = [str(p.relative_to(vault)) for p in notes]
    vectors = compute_tfidf_vectors(texts)

    pairs: list[tuple[str, str, float]] = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            s = round(sparse_cosine(vectors[i], vectors[j]), 3)
            if s >= args.threshold:
                pairs.append((labels[i], labels[j], s))
    pairs.sort(key=lambda x: -x[2])

    clusters = cluster(pairs)

    if args.json:
        print(json.dumps(
            {"threshold": args.threshold, "note_count": len(labels),
             "pairs": [{"a": a, "b": b, "similarity": s} for a, b, s in pairs],
             "clusters": clusters},
            ensure_ascii=False, indent=2))
    else:
        print(f"扫描笔记 {len(labels)} 篇，阈值 {args.threshold}\n")
        if not pairs:
            print("未发现超过阈值的重复笔记。")
            return
        for idx, c in enumerate(clusters, 1):
            print(f"重复簇 {idx}：")
            for n in c:
                print(f"  - {n}")
            related = [(a, b, s) for a, b, s in pairs if a in c and b in c]
            top = max(related, key=lambda x: x[2])
            hint = ("完全重复，建议归档副本" if top[2] > 0.95
                    else "高度重合，建议合并或拆分公共部分" if top[2] > 0.8
                    else "局部重合，人工确认是合并还是互链")
            print(f"  最高相似度 {top[2]} -> {hint}\n")


if __name__ == "__main__":
    main()
