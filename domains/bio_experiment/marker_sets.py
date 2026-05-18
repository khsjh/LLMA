from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Set, Any

import yaml

from agent.config import resolve_path


def load_marker_sets(path: str | Path) -> Dict[str, Dict[str, List[str]]]:
    p = resolve_path(path)
    if not p.exists():
        return {}
    with p.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def flatten_marker_sets(marker_sets: Dict[str, Dict[str, List[str]]]) -> Dict[str, Set[str]]:
    flattened: Dict[str, Set[str]] = {}
    for category, sets in marker_sets.items():
        if not isinstance(sets, dict):
            continue
        for set_name, genes in sets.items():
            key = f"{category}.{set_name}"
            flattened[key] = {str(g).upper() for g in genes}
    return flattened


def marker_overlap(genes: List[str], marker_sets: Dict[str, Dict[str, List[str]]]) -> Dict[str, Any]:
    query_genes = {str(g).upper() for g in genes if str(g).strip()}
    flat = flatten_marker_sets(marker_sets)
    result: Dict[str, Any] = {}
    for name, markers in flat.items():
        overlap = sorted(query_genes & markers)
        if overlap:
            result[name] = {
                "overlap_genes": overlap,
                "overlap_count": len(overlap),
                "marker_set_size": len(markers),
                "overlap_fraction": round(len(overlap) / max(len(markers), 1), 3),
            }
    return dict(sorted(result.items(), key=lambda kv: kv[1]["overlap_count"], reverse=True))
