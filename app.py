"""
app.py
------
Streamlit application: Graph Explorer + Conversational Query Interface.
Run with: streamlit run app.py
"""

import streamlit as st
import networkx as nx
from pyvis.network import Network
import tempfile
import os
import json
from pathlib import Path

from database import db_exists, run_query, get_broken_flows, get_order_full_trace
from graph_builder import build_graph, get_node_neighbors, graph_summary
from llm import ask

# ── Page config ────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Order-to-Cash Graph Explorer",
    page_icon="🔷",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ─────────────────────────────────────────────────────────────────
st.markdown("""
<style>
    .main { padding-top: 1rem; }
    .stChatMessage { border-radius: 8px; }
    .metric-card {
        background: #f8f9fa;
        border-radius: 8px;
        padding: 12px;
        text-align: center;
        border: 1px solid #e0e0e0;
    }
    .node-info {
        background: #f0f4ff; /* This is the light blue background */
        border-radius: 8px;
        padding: 12px;
        border-left: 4px solid #7F77DD;
        font-size: 13px;
        color: #1e1e1e; /* <--- ADD THIS LINE to make the text visible! */
    }
    .sql-block {
        background: #1e1e1e;
        color: #d4d4d4;
        border-radius: 6px;
        padding: 10px;
        font-family: monospace;
        font-size: 12px;
        white-space: pre-wrap;
        overflow-x: auto;
    }
</style>
""", unsafe_allow_html=True)


# ── Guard: DB must exist ───────────────────────────────────────────────────────
if not db_exists():
    st.error("⚠️ Database not found. Run `python ingest.py` first to load the data.")
    st.code("python ingest.py", language="bash")
    st.stop()


# ── Session state ──────────────────────────────────────────────────────────────
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "graph" not in st.session_state:
    st.session_state.graph = None
if "selected_node" not in st.session_state:
    st.session_state.selected_node = None
if "graph_limit" not in st.session_state:
    st.session_state.graph_limit = 80


# ── Load graph (cached) ────────────────────────────────────────────────────────
@st.cache_resource(show_spinner="Building graph...")
def load_graph(limit: int):
    return build_graph(limit=limit)


# ── Render pyvis graph → HTML ──────────────────────────────────────────────────
def render_pyvis(G: nx.DiGraph, highlight_ids: list = None) -> str:
    net = Network(
        height="750px",
        width="100%",
        directed=True,
        bgcolor="#ffffff",
        font_color="#333333",
    )
    net.barnes_hut(
        gravity=-8000,
        central_gravity=0.3,
        spring_length=120,
        spring_strength=0.05,
        damping=0.09,
    )

    highlight_ids = highlight_ids or []

    for node_id, data in G.nodes(data=True):
        color = data.get("color", "#888888")
        size = data.get("size", 20)
        label = data.get("label", node_id)
        title = data.get("title", node_id)

        if highlight_ids and node_id in highlight_ids:
            border_color = "#FF4444"
            border_width = 4
        else:
            border_color = color
            border_width = 1

        net.add_node(
            node_id,
            label=label,
            title=title,
            color={"background": color, "border": border_color},
            size=size,
            borderWidth=border_width,
            font={"size": 10, "color": "#222222"},
        )

    for src, dst, data in G.edges(data=True):
        net.add_edge(
            src, dst,
            label=data.get("label", ""),
            arrows="to",
            color="#aaaaaa",
            font={"size": 8, "color": "#666666"},
            smooth={"type": "curvedCW", "roundness": 0.2},
        )

    # Write to temp file and read back
    with tempfile.NamedTemporaryFile(delete=False, suffix=".html", mode="w") as f:
        net.save_graph(f.name)
        tmp_path = f.name

    with open(tmp_path, "r", encoding="utf-8") as f:
        html = f.read()
    os.unlink(tmp_path)
    return html


# ── Sidebar ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("🔷 O2C Graph Explorer")
    st.caption("SAP Order-to-Cash — graph + chat interface")
    st.divider()

    st.subheader("Graph settings")
    graph_limit = st.slider(
        "Max sales orders to display",
        min_value=20, max_value=200, value=180, step=10,
        help="Larger values show more data but render slower"
    )
    if graph_limit != st.session_state.graph_limit:
        st.session_state.graph_limit = graph_limit
        st.cache_resource.clear()
        st.rerun()

    filter_type = st.multiselect(
        "Show node types",
        options=["SalesOrder", "Delivery", "BillingDoc", "Payment",
                 "Customer", "Product", "Plant"],
        default=["SalesOrder", "Delivery", "BillingDoc", "Payment", "Customer","Product", "Plant"],
    )

   
    # st.divider()
    if st.button("Clear chat", use_container_width=True):
        st.session_state.chat_history = []
        st.rerun()

    st.divider()
    st.caption("Built with Streamlit · NetworkX · pyvis · Gemini Flash 2.0")


# ── Main layout ────────────────────────────────────────────────────────────────
G = load_graph(st.session_state.graph_limit)
summary = graph_summary(G)

# Filter graph by node type
if filter_type:
    visible_nodes = [n for n, d in G.nodes(data=True) if d.get("node_type") in filter_type]
    G_filtered = G.subgraph(visible_nodes)
else:
    G_filtered = G

# Header metrics
col1, col2, col3, col4, col5 = st.columns(5)
type_counts = summary["node_types"]
col1.metric("Sales Orders", type_counts.get("SalesOrder", 0))
col2.metric("Deliveries", type_counts.get("Delivery", 0))
col3.metric("Invoices", type_counts.get("BillingDoc", 0))
col4.metric("Payments", type_counts.get("Payment", 0))
col5.metric("Total edges", summary["total_edges"])

st.divider()

# Two-column layout
graph_col, chat_col = st.columns([6, 4])

# ── LEFT: Graph ────────────────────────────────────────────────────────────────
with graph_col:
    st.subheader("Graphhh Explorerer")
    st.caption("Hover nodes for details. Use the chat to highlight related nodes.")

    # Determine nodes to highlight from last chat response
    highlight_nodes = st.session_state.get("highlight_nodes", [])

    graph_html = render_pyvis(G_filtered, highlight_ids=highlight_nodes)
    st.components.v1.html(graph_html, height=815, scrolling=False)

    # Node lookup
    st.subheader("Node Inspector")
    node_input = st.text_input(
        "Enter a document ID to inspect",
        placeholder="e.g. 740506 or 80737721 or 90504248",
        help="Enter a Sales Order, Delivery, or Billing Document number"
    )

    st.caption("💡 **Example IDs to try:** `740506` (Order), `80737721` (Delivery)")

    if node_input:
        # Try to find matching node
        matching = [n for n in G.nodes()
                    if node_input in str(G.nodes[n].get("entity_id", ""))]
        if matching:
            node_id = matching[0]
            info = get_node_neighbors(G, node_id)
            node_data = info.get("node", {})

            st.markdown(f"""<div class='node-info'>
                <b>{node_data.get('node_type', '')}:</b> {node_data.get('entity_id', '')}<br>
                {node_data.get('title', '').replace(chr(10), '<br>')}
            </div>""", unsafe_allow_html=True)

            inc = info.get("incoming", [])
            out = info.get("outgoing", [])
            if inc:
                st.caption(f"Incoming ({len(inc)}): " +
                           ", ".join(d.get("entity_id", n) for n, d in
                                     [(i["id"], i) for i in inc]))
            if out:
                st.caption(f"Outgoing ({len(out)}): " +
                           ", ".join(d.get("entity_id", n) for n, d in
                                     [(i["id"], i) for i in out]))

            # Full trace for sales orders
            if node_data.get("node_type") == "SalesOrder":
                trace = get_order_full_trace(node_data["entity_id"])
                if trace:
                    st.caption("Full O2C trace:")
                    st.dataframe(trace, use_container_width=True)
        else:
            st.warning(f"No node found with ID containing '{node_input}'")


# ── RIGHT: Chat ────────────────────────────────────────────────────────────────
with chat_col:
    st.subheader("Ask the Data")
    st.caption("Ask anything about orders, deliveries, billing, payments, or customers.")

    # Chat history display
    chat_container = st.container(height=500)
    with chat_container:
        if not st.session_state.chat_history:
            st.info(
                "Ask a question about the Order-to-Cash data.\n\n"
                "**Examples:**\n"
                "- Which products have the most billing documents?\n"
                "- Show broken order flows\n"
                "- Which customers have outstanding invoices?"
            )

        for msg in st.session_state.chat_history:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])
                # Show SQL if present
                if msg.get("sql"):
                    with st.expander("View SQL", expanded=False):
                        st.markdown(
                            f'<div class="sql-block">{msg["sql"]}</div>',
                            unsafe_allow_html=True
                        )
                # Show data table if present
                if msg.get("rows") and len(msg["rows"]) > 0:
                    with st.expander(f"View data ({len(msg['rows'])} rows)", expanded=False):
                        st.dataframe(msg["rows"][:20], use_container_width=True)

    # Input
    user_input = st.chat_input("Ask a question about your O2C data...")

    if user_input:
        # Add user message
        st.session_state.chat_history.append({
            "role": "user",
            "content": user_input
        })

        # Get answer
        with st.spinner("Thinking..."):
            result = ask(
                question=user_input,
                history=[m for m in st.session_state.chat_history
                         if m["role"] in ("user", "assistant")]
            )

        # Build assistant message
        assistant_msg = {
            "role": "assistant",
            "content": result["answer"],
            "sql": result.get("sql"),
            "rows": result.get("rows"),
            "guardrailed": result.get("guardrailed", False),
        }

        # Try to extract entity IDs from results to highlight in graph
        highlight = []
        if result.get("rows"):
            for row in result["rows"][:10]:
                for key, val in row.items():
                    if val and any(k in key.lower() for k in
                                   ["salesorder", "delivery", "billing", "document"]):
                        node_candidates = [
                            f"SO_{val}", f"DEL_{val}", f"BILL_{val}", f"PAY_{val}"
                        ]
                        for nc in node_candidates:
                            if nc in G.nodes():
                                highlight.append(nc)
        st.session_state.highlight_nodes = list(set(highlight))

        st.session_state.chat_history.append(assistant_msg)
        st.rerun()
