from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Set
import argparse
import json
import re
import sys

import requests

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agent.attachments import make_attachments
from agent.clients import make_embedding_client
from agent.config import apply_no_cloud_policy, ensure_project_dirs, load_config
from agent.models import ChatRequest
from agent.vectorstore import build_indices
from services.chat_service import ChatService


def required_models(cfg: dict) -> List[str]:
    models = [cfg["models"]["llm"], cfg["models"]["embedding"]]
    if cfg.get("models", {}).get("vision"):
        models.append(cfg["models"]["vision"])
    return list(dict.fromkeys(models))


def model_aliases(model_name: str) -> Set[str]:
    model_name = model_name.strip()
    aliases = {model_name}
    if ":" not in model_name:
        aliases.add(f"{model_name}:latest")
    if model_name.endswith(":latest"):
        aliases.add(model_name.removesuffix(":latest"))
    return aliases


def has_model(required_model: str, installed_models: Set[str]) -> bool:
    return bool(model_aliases(required_model) & installed_models)


def ollama_tags(cfg: dict) -> List[str]:
    base_url = cfg["runtime"]["ollama_base_url"]
    timeout = int(cfg["runtime"].get("request_timeout_seconds", 1200))
    response = requests.get(f"{base_url}/api/tags", timeout=min(timeout, 30))
    response.raise_for_status()
    payload = response.json()
    tags: Set[str] = set()
    for model_info in payload.get("models", []):
        if model_info.get("name"):
            tags.add(model_info["name"])
        if model_info.get("model"):
            tags.add(model_info["model"])
    return sorted(tags)


def pull_model_http(cfg: dict, model: str) -> None:
    base_url = cfg["runtime"]["ollama_base_url"]
    timeout = int(cfg["runtime"].get("request_timeout_seconds", 1200))
    print(f"Pulling model through Ollama HTTP API: {model}")
    with requests.post(f"{base_url}/api/pull", json={"model": model}, stream=True, timeout=timeout) as response:
        response.raise_for_status()
        for raw_line in response.iter_lines():
            if not raw_line:
                continue
            try:
                data = json.loads(raw_line.decode("utf-8"))
            except json.JSONDecodeError:
                continue
            if data.get("status"):
                print(data["status"])
            if data.get("error"):
                raise RuntimeError(data["error"])


def health(pull_missing: bool = False) -> None:
    cfg = load_config()
    answer_cfg = cfg.get("answer", {})
    print("Ollama base URL:", cfg["runtime"]["ollama_base_url"])
    print("Chat endpoint:", cfg["runtime"]["llm_endpoint"])
    print("Embedding endpoint:", cfg["runtime"]["embedding_endpoint"])
    print("LLM:", cfg["models"]["llm"])
    print("Embedding:", cfg["models"]["embedding"])
    print("Vision:", cfg["models"].get("vision"))
    print("Default num_predict:", answer_cfg.get("num_predict"))
    print("Long num_predict:", answer_cfg.get("long_num_predict"))
    print("Extra-long num_predict:", answer_cfg.get("extra_long_num_predict"))
    print("Web database:", cfg.get("web", {}).get("database_path"))

    installed = set(ollama_tags(cfg))
    required = required_models(cfg)
    print("Installed Ollama models:", ", ".join(sorted(installed)) if installed else "(none)")
    missing = [model for model in required if not has_model(model, installed)]
    if not missing:
        print("All required Ollama models are available.")
        return
    print("Missing Ollama models:", ", ".join(missing))
    if not pull_missing:
        raise SystemExit("Run with --pull-missing or pull models on the host first.")
    for model in missing:
        pull_model_http(cfg, model)
    print("Model preparation complete.")


def build_index(rebuild: bool = False) -> None:
    cfg = load_config()
    ensure_project_dirs(cfg)
    embed_client = make_embedding_client(cfg)
    counts = build_indices(cfg, embed_client, rebuild=rebuild)
    print("Index build complete:")
    for domain, count in counts.items():
        print(f"- {domain}: {count} chunks")


def parse_chat_prefixes(user_input: str, default_debug: bool = False, default_show_thinking: bool = False) -> tuple[str, bool, bool]:
    debug_mode = default_debug
    thinking_mode = default_show_thinking
    tokens = user_input.strip().split()
    while tokens and tokens[0] in {"/debug", "/think"}:
        prefix = tokens.pop(0)
        if prefix == "/debug":
            debug_mode = True
        elif prefix == "/think":
            thinking_mode = True
    return " ".join(tokens).strip(), debug_mode, thinking_mode


def _suppress_mpl_warnings() -> None:
    import warnings
    import logging
    warnings.filterwarnings("ignore", category=UserWarning)
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    logging.getLogger("matplotlib").setLevel(logging.CRITICAL)
    logging.getLogger("matplotlib.font_manager").setLevel(logging.CRITICAL)
    logging.getLogger("PIL").setLevel(logging.CRITICAL)


def _setup_mpl() -> None:
    _suppress_mpl_warnings()
    import matplotlib
    matplotlib.use("Agg")


def _set_korean_font() -> None:
    try:
        from matplotlib import font_manager
        import matplotlib
        candidates = [
            "NanumGothic", "Malgun Gothic", "AppleGothic",
            "UnDotum", "Noto Sans CJK KR", "Noto Sans KR",
        ]
        available = {f.name for f in font_manager.fontManager.ttflist}
        for name in candidates:
            if name in available:
                matplotlib.rc("font", family=name)
                matplotlib.rc("axes", unicode_minus=False)
                return
    except Exception:
        pass


def _extract_markdown_tables(text: str) -> List[List[str]]:
    tables: List[List[str]] = []
    current: List[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and "|" in stripped[1:]:
            current.append(stripped)
        else:
            if len(current) >= 2:
                tables.append(current)
            current = []
    if len(current) >= 2:
        tables.append(current)
    return tables


def _parse_markdown_table(lines: List[str]):
    headers = None
    rows = []
    for line in lines:
        if re.match(r"^\|[-\s:|]+\|$", line):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if headers is None:
            headers = cells
        else:
            rows.append(cells)
    return headers, rows


def _maybe_transpose(headers, rows):
    """Transpose table when columns >> rows for better readability."""
    if not headers or not rows:
        return headers, rows
    n_cols = len(headers)
    n_rows = len(rows)
    if n_cols > 3 and n_rows < n_cols:
        new_headers = ["항목"] + [f"항목 {i + 1}" for i in range(n_rows)]
        new_rows = [
            [headers[ci]] + [rows[ri][ci] if ci < len(rows[ri]) else "" for ri in range(n_rows)]
            for ci in range(n_cols)
        ]
        return new_headers, new_rows
    return headers, rows


def _save_table_xlsx(headers, rows, path: Path) -> None:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    # Style header row
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in rows:
        ws.append(row)
    # Auto-width columns
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)
    wb.save(str(path))


def _save_table_csv(headers, rows, path: Path, delimiter: str = ",") -> None:
    import csv
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow(headers)
        writer.writerows(rows)


def _save_table_image(headers, rows, path: Path) -> None:
    _setup_mpl()
    import matplotlib.pyplot as plt

    _set_korean_font()
    n_cols = len(headers) if headers else 1
    n_rows = len(rows)
    fig_w = max(8, n_cols * 2.5)
    fig_h = max(3, n_rows * 0.55 + 1.5)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.axis("off")
    all_rows = [headers] + rows if headers else rows
    col_count = max(len(r) for r in all_rows)
    normalized = [r + [""] * (col_count - len(r)) for r in all_rows]
    table = ax.table(
        cellText=normalized[1:], colLabels=normalized[0],
        loc="center", cellLoc="center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.6)
    plt.tight_layout()
    fig.savefig(str(path), dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def _parse_mermaid(code: str):
    """Extract nodes and directed edges from mermaid graph code."""
    nodes: dict = {}
    edges: list = []
    for line in code.splitlines():
        line = line.strip()
        if not line or line.startswith("%%") or re.match(r"^style\s+", line, re.I):
            continue
        if re.match(r"^(graph|flowchart)\s+", line, re.I):
            continue
        if re.match(r"^subgraph\s+", line, re.I) or line.lower() == "end":
            continue
        # Edge: A --> B or A --text--> B or A -->|text| B
        e = re.match(r"^(\w+)\s*(?:--[^>]*)?\s*-->\s*(?:\|[^|]*\|)?\s*(\w+)", line)
        if e:
            edges.append((e.group(1), e.group(2)))
            continue
        # Node: A[label] or A([label]) or A{label}
        n = re.match(r"^(\w+)[\[\({\[]+(.+?)[\]\)}\]]+$", line)
        if n:
            label = re.sub(r"^[\[\({\[]+|[\]\)}\]]+$", "", n.group(2))
            nodes[n.group(1)] = label
    for f, t in edges:
        nodes.setdefault(f, f)
        nodes.setdefault(t, t)
    return nodes, edges


def _compute_mermaid_layout(nodes: dict, edges: list) -> dict:
    try:
        import networkx as nx
        G = nx.DiGraph()
        G.add_nodes_from(nodes)
        G.add_edges_from([(f, t) for f, t in edges if f in nodes and t in nodes])
        return nx.spring_layout(G, seed=42, k=2.5)
    except ImportError:
        pass
    # Fallback: BFS layered layout
    out_e: dict = {n: [] for n in nodes}
    in_e: dict = {n: [] for n in nodes}
    for f, t in edges:
        if f in nodes and t in nodes:
            out_e[f].append(t)
            in_e[t].append(f)
    roots = [n for n in nodes if not in_e[n]] or list(nodes)[:1]
    layers: dict = {r: 0 for r in roots}
    q = list(roots)
    while q:
        cur = q.pop(0)
        for nxt in out_e[cur]:
            new_l = layers[cur] + 1
            if nxt not in layers or layers[nxt] < new_l:
                layers[nxt] = new_l
                q.append(nxt)
    groups: dict = {}
    for n, l in layers.items():
        groups.setdefault(l, []).append(n)
    pos: dict = {}
    for l, members in groups.items():
        for i, n in enumerate(members):
            pos[n] = (i - len(members) / 2.0, -float(l))
    max_l = max(layers.values(), default=0)
    for n in nodes:
        pos.setdefault(n, (0.0, -(max_l + 1.0)))
    return pos


def _mermaid_to_png(code: str, path: Path) -> bool:
    """Render mermaid code as PNG using matplotlib. Returns True on success."""
    _setup_mpl()
    import matplotlib.pyplot as plt

    nodes, edges = _parse_mermaid(code)
    if not nodes:
        return False

    _set_korean_font()
    pos = _compute_mermaid_layout(nodes, edges)

    fig, ax = plt.subplots(figsize=(14, 9))
    ax.set_aspect("equal")
    ax.axis("off")
    fig.patch.set_facecolor("white")

    for f, t in edges:
        if f not in pos or t not in pos:
            continue
        x1, y1 = pos[f]
        x2, y2 = pos[t]
        ax.annotate(
            "", xy=(x2, y2), xytext=(x1, y1),
            arrowprops=dict(
                arrowstyle="->", color="#6b7280", lw=1.5,
                connectionstyle="arc3,rad=0.05",
            ),
            zorder=2,
        )

    for nid, label in nodes.items():
        if nid not in pos:
            continue
        x, y = pos[nid]
        ax.text(
            x, y, label, ha="center", va="center", fontsize=8, zorder=3,
            bbox=dict(boxstyle="round,pad=0.5", facecolor="#dbeafe",
                      edgecolor="#3b82f6", linewidth=1.5),
        )

    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    margin = 1.5
    ax.set_xlim(min(xs) - margin, max(xs) + margin)
    ax.set_ylim(min(ys) - margin, max(ys) + margin)
    plt.tight_layout()
    fig.savefig(str(path), dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return True


def _strip_mermaid_for_display(text: str) -> str:
    """Remove mermaid blocks from terminal output (saved as PNG separately)."""
    return re.sub(
        r"```mermaid\n.*?```",
        "[도식 → outputs/ 폴더에 PNG 파일로 저장됨]",
        text,
        flags=re.DOTALL,
    )


def _save_outputs(answer: str, cfg: dict, table_format: str = "xlsx") -> List[Path]:
    from agent.config import resolve_path

    output_dir = resolve_path(cfg.get("outputs", {}).get("figure_dir", "./outputs"))
    output_dir.mkdir(parents=True, exist_ok=True)

    saved: List[Path] = []

    # Save mermaid diagrams as PNG
    mermaid_blocks = re.findall(r"```mermaid\n(.*?)```", answer, re.DOTALL)
    for i, code in enumerate(mermaid_blocks, start=1):
        png_path = output_dir / f"diagram_{i}.png"
        try:
            ok = _mermaid_to_png(code.strip(), png_path)
            if ok:
                saved.append(png_path)
        except Exception as exc:
            sys.stderr.write(f"[diagram 저장 실패: {exc}]\n")

    # Save tables in requested format
    tables = _extract_markdown_tables(answer)
    for i, table_lines in enumerate(tables, start=1):
        headers, rows = _parse_markdown_table(table_lines)
        if not headers or not rows:
            continue
        headers, rows = _maybe_transpose(headers, rows)
        fmt = table_format.lower().lstrip(".")
        try:
            if fmt == "xlsx":
                out_path = output_dir / f"table_{i}.xlsx"
                _save_table_xlsx(headers, rows, out_path)
            elif fmt == "csv":
                out_path = output_dir / f"table_{i}.csv"
                _save_table_csv(headers, rows, out_path, delimiter=",")
            elif fmt == "tsv":
                out_path = output_dir / f"table_{i}.tsv"
                _save_table_csv(headers, rows, out_path, delimiter="\t")
            elif fmt == "png":
                out_path = output_dir / f"table_{i}.png"
                _save_table_image(headers, rows, out_path)
            elif fmt == "pdf":
                out_path = output_dir / f"table_{i}.pdf"
                _save_table_image(headers, rows, out_path)
            else:
                out_path = output_dir / f"table_{i}.xlsx"
                _save_table_xlsx(headers, rows, out_path)
            saved.append(out_path)
        except Exception as exc:
            sys.stderr.write(f"[table 저장 실패: {exc}]\n")

    return saved


def print_response(
    response,
    debug: bool = False,
    cfg: dict = None,
    table_format: str = "xlsx",
) -> None:
    if debug:
        print("[Planner decision]")
        print(json.dumps(response.decision.__dict__, ensure_ascii=False, indent=2))
        print("[Artifacts]")
        print(json.dumps(response.artifacts, ensure_ascii=False, indent=2))
        print("[Generation]")
        print(json.dumps({
            "output_profile": response.debug_info.get("output_profile"),
            "num_predict": response.debug_info.get("num_predict"),
        }, ensure_ascii=False, indent=2))
        usage = response.debug_info.get("usage")
        if usage:
            print("[Usage]")
            print(json.dumps(usage, ensure_ascii=False, indent=2))
        contexts = response.debug_info.get("retrieved_contexts", [])
        if contexts:
            print("[Retrieved contexts]")
            for i, ctx in enumerate(contexts, 1):
                meta = ctx.get("metadata", {})
                print(f"{i}. collection={ctx.get('collection')} source={meta.get('source_file')} page={meta.get('page')} distance={ctx.get('distance')}")
        print()

    display_text = _strip_mermaid_for_display(response.answer)
    print(display_text)

    if cfg is not None:
        saved = _save_outputs(response.answer, cfg, table_format=table_format)
        if saved:
            print("\n[저장된 파일]")
            for p in saved:
                print(f"  {p}")


def chat(
    question: str | None = None,
    images: List[str] | None = None,
    tables: List[str] | None = None,
    pdfs: List[str] | None = None,
    files: List[str] | None = None,
    debug: bool = False,
    show_thinking: bool = False,
    num_predict_override: int | None = None,
    table_format: str = "xlsx",
) -> None:
    cfg = load_config()
    ensure_project_dirs(cfg)
    service = ChatService(cfg)

    attachments = make_attachments(images=images, tables=tables, pdfs=pdfs, files=files)
    if question:
        request = ChatRequest(
            question=question,
            attachments=attachments,
            debug=debug,
            show_thinking=show_thinking,
            num_predict_override=num_predict_override,
        )
        response = service.handle(request)
        print_response(response, debug=debug, cfg=cfg, table_format=table_format)
        return

    print("Local AI Math/Bio Agent")
    print("종료하려면 q, quit, exit 입력")
    print("/debug 또는 /think prefix 사용 가능")
    print("이미지/테이블/PDF는 단일 질문 CLI 옵션 --image, --table, --pdf, --file 사용을 권장합니다.")
    print("Ollama:", cfg["runtime"]["ollama_base_url"])
    print("LLM:", cfg["models"]["llm"], "| Vision:", cfg["models"].get("vision"), "| Embedding:", cfg["models"]["embedding"])

    while True:
        user_input = input("\nUser > ").strip()
        if user_input.lower() in {"q", "quit", "exit"}:
            break
        if not user_input:
            continue
        if user_input.lower() == "/health":
            health(pull_missing=False)
            continue
        user_input, debug_mode, thinking_mode = parse_chat_prefixes(user_input, debug, show_thinking)
        if not user_input:
            continue
        request = ChatRequest(
            question=user_input,
            attachments=[],
            debug=debug_mode,
            show_thinking=thinking_mode,
            num_predict_override=num_predict_override,
        )
        response = service.handle(request)
        print_response(response, debug=debug_mode, cfg=cfg, table_format=table_format)


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if not argv_list:
        argv_list.insert(0, "chat")
    elif argv_list[0].startswith("-") and argv_list[0] not in {"-h", "--help"}:
        argv_list.insert(0, "chat")

    parser = argparse.ArgumentParser(description="Local AI Math/Bio Agent")
    subparsers = parser.add_subparsers(dest="command")

    chat_parser = subparsers.add_parser("chat", help="Start chat or ask one question")
    chat_parser.add_argument("--question", type=str, default=None)
    chat_parser.add_argument("--image", action="append", default=[])
    chat_parser.add_argument("--table", action="append", default=[])
    chat_parser.add_argument("--pdf", action="append", default=[])
    chat_parser.add_argument("--file", action="append", default=[])
    chat_parser.add_argument("--debug", action="store_true")
    chat_parser.add_argument("--show-thinking", action="store_true")
    chat_parser.add_argument("--num-predict", type=int, default=None)
    chat_parser.add_argument(
        "--table-format",
        type=str,
        default="xlsx",
        choices=["xlsx", "csv", "tsv", "png", "pdf"],
        help="Table output format (default: xlsx)",
    )

    health_parser = subparsers.add_parser("health", help="Check Ollama and model availability")
    health_parser.add_argument("--pull-missing", action="store_true")

    build_parser = subparsers.add_parser("build-index", help="Build domain RAG indices")
    build_parser.add_argument("--rebuild", action="store_true")

    web_parser = subparsers.add_parser("web", help="Start FastAPI web server")
    web_parser.add_argument("--host", type=str, default="0.0.0.0")
    web_parser.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv_list)
    if args.command is None:
        args.command = "chat"
    return args


def main() -> None:
    apply_no_cloud_policy()
    args = parse_args()
    if args.command == "health":
        health(pull_missing=args.pull_missing)
        return
    if args.command == "build-index":
        build_index(rebuild=args.rebuild)
        return
    if args.command == "chat":
        chat(
            question=args.question,
            images=args.image,
            tables=args.table,
            pdfs=args.pdf,
            files=args.file,
            debug=args.debug,
            show_thinking=args.show_thinking,
            num_predict_override=args.num_predict,
            table_format=args.table_format,
        )
        return
    if args.command == "web":
        import uvicorn
        uvicorn.run("web.app:app", host=args.host, port=args.port, reload=False)
        return
    raise SystemExit(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
