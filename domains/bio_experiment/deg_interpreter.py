from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional
import math

import pandas as pd

from agent.config import resolve_path
from domains.bio_experiment.marker_sets import load_marker_sets, marker_overlap

GENE_COLUMNS = ["gene", "genes", "symbol", "gene_symbol", "gene_name", "external_gene_name", "feature"]
LOG2FC_COLUMNS = ["log2fc", "log2foldchange", "avg_log2fc", "avg_logfc", "logfc"]
PADJ_COLUMNS = ["padj", "p_adj", "p_adj_val", "fdr", "qvalue", "q_value", "adj_p_val", "adjusted_pvalue"]
PVALUE_COLUMNS = ["pvalue", "p_value", "p_val", "p.val", "p"]
BASEMEAN_COLUMNS = ["basemean", "mean", "mean_expression", "avg_expr", "average_expression"]


def _norm_col(col: str) -> str:
    return str(col).strip().lower().replace(" ", "_").replace("-", "_")


def detect_column(columns: List[str], candidates: List[str]) -> Optional[str]:
    normalized = {_norm_col(c): c for c in columns}
    for candidate in candidates:
        if candidate in normalized:
            return normalized[candidate]
    for col in columns:
        n = _norm_col(col)
        for candidate in candidates:
            if candidate in n:
                return col
    return None


def read_table(path: str | Path) -> pd.DataFrame:
    p = resolve_path(path)
    suffix = p.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(p)
    if suffix == ".tsv" or suffix == ".txt":
        return pd.read_csv(p, sep="\t")
    return pd.read_csv(p)


def _safe_float_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def interpret_deg_table(
    table_path: str | Path,
    thresholds: Dict[str, Any],
    marker_sets_path: str | Path,
) -> Dict[str, Any]:
    df = read_table(table_path)
    columns = list(df.columns)

    gene_col = detect_column(columns, GENE_COLUMNS)
    log2fc_col = detect_column(columns, LOG2FC_COLUMNS)
    padj_col = detect_column(columns, PADJ_COLUMNS)
    pvalue_col = detect_column(columns, PVALUE_COLUMNS)
    basemean_col = detect_column(columns, BASEMEAN_COLUMNS)

    if gene_col is None:
        raise ValueError(f"Could not detect gene column. Available columns: {columns}")
    if log2fc_col is None:
        raise ValueError(f"Could not detect log2FC column. Available columns: {columns}")

    work = df.copy()
    work[gene_col] = work[gene_col].astype(str)
    work[log2fc_col] = _safe_float_series(work[log2fc_col])
    if padj_col:
        work[padj_col] = _safe_float_series(work[padj_col])
    if pvalue_col:
        work[pvalue_col] = _safe_float_series(work[pvalue_col])

    mask = work[log2fc_col].notna()

    padj_threshold = thresholds.get("padj_threshold")
    pvalue_threshold = thresholds.get("pvalue_threshold")
    abs_log2fc_threshold = thresholds.get("abs_log2fc_threshold")
    log2fc_gt = thresholds.get("log2fc_gt")
    log2fc_lt = thresholds.get("log2fc_lt")
    direction = thresholds.get("direction", "both")

    if padj_threshold is not None and padj_col:
        mask &= work[padj_col] <= float(padj_threshold)
    elif pvalue_threshold is not None and pvalue_col:
        mask &= work[pvalue_col] <= float(pvalue_threshold)

    if log2fc_gt is not None:
        mask &= work[log2fc_col] > float(log2fc_gt)
    elif log2fc_lt is not None:
        mask &= work[log2fc_col] < float(log2fc_lt)
    elif abs_log2fc_threshold is not None:
        if direction == "up":
            mask &= work[log2fc_col] >= float(abs_log2fc_threshold)
        elif direction == "down":
            mask &= work[log2fc_col] <= -float(abs_log2fc_threshold)
        else:
            mask &= work[log2fc_col].abs() >= float(abs_log2fc_threshold)
    else:
        if direction == "up":
            mask &= work[log2fc_col] > 0
        elif direction == "down":
            mask &= work[log2fc_col] < 0

    filtered = work.loc[mask].copy()
    up = filtered[filtered[log2fc_col] > 0].copy()
    down = filtered[filtered[log2fc_col] < 0].copy()
    sort_col = padj_col or pvalue_col or log2fc_col
    ascending = sort_col != log2fc_col
    top_n = int(thresholds.get("top_n", 30))

    def top_records(frame: pd.DataFrame) -> List[Dict[str, Any]]:
        if frame.empty:
            return []
        selected = frame.sort_values(sort_col, ascending=ascending).head(top_n)
        keep_cols = [c for c in [gene_col, log2fc_col, padj_col, pvalue_col, basemean_col] if c]
        return selected[keep_cols].replace({pd.NA: None}).to_dict(orient="records")

    top_up_records = top_records(up)
    top_down_records = top_records(down)
    top_up_genes = [r[gene_col] for r in top_up_records]
    top_down_genes = [r[gene_col] for r in top_down_records]

    marker_sets = load_marker_sets(marker_sets_path)
    overlap_input = list(filtered[gene_col].dropna().astype(str).unique())
    marker_hits = marker_overlap(overlap_input, marker_sets)

    return {
        "table_path": str(table_path),
        "total_rows": int(len(work)),
        "detected_columns": {
            "gene": gene_col,
            "log2fc": log2fc_col,
            "padj": padj_col,
            "pvalue": pvalue_col,
            "base_mean": basemean_col,
        },
        "thresholds": thresholds,
        "filtered_gene_count": int(len(filtered)),
        "up_gene_count": int(len(up)),
        "down_gene_count": int(len(down)),
        "top_up_genes": top_up_records,
        "top_down_genes": top_down_records,
        "marker_overlap": marker_hits,
        "interpretation_notes": [
            "This summary interprets an already generated DEG table. It does not rerun normalization or statistical modeling.",
            "Marker overlap is based on curated internal marker sets and should be treated as supportive evidence, not proof of cell identity or causality.",
        ],
    }
