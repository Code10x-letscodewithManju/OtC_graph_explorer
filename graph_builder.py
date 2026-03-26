"""
graph_builder.py
----------------
Builds a NetworkX directed graph from SQLite data.
Nodes = business entities. Edges = relationships.
Called at app startup and cached.
"""

import sqlite3
import networkx as nx
from database import get_conn, run_query

# Node type → display color for pyvis
NODE_COLORS = {
    "SalesOrder":    "#7F77DD",   # purple
    "Delivery":      "#1D9E75",   # teal
    "BillingDoc":    "#EF9F27",   # amber
    "Payment":       "#639922",   # green
    "Customer":      "#D85A30",   # coral
    "Product":       "#378ADD",   # blue
    "Plant":         "#888780",   # gray
    "JournalEntry":  "#639922",   # green
    "Cancellation":  "#E24B4A",   # red
}

NODE_SIZES = {
    "SalesOrder":  25,
    "Delivery":    22,
    "BillingDoc":  22,
    "Payment":     20,
    "Customer":    28,
    "Product":     20,
    "Plant":       18,
    "JournalEntry":18,
    "Cancellation":18,
}


def build_graph(limit: int = 100) -> nx.DiGraph:
    """
    Build the full O2C graph from SQLite.
    limit: max sales orders to include (keeps graph manageable in UI).
    Returns a NetworkX DiGraph.
    """
    G = nx.DiGraph()

    conn = get_conn()

    # ── 1. Customer nodes ──────────────────────────────────────────────
    customers = conn.execute("""
        SELECT DISTINCT businessPartner
        FROM business_partners
        LIMIT ?
    """, (limit * 2,)).fetchall()

    for row in customers:
        bp = row[0]
        if bp:
            G.add_node(f"CUST_{bp}",
                       node_type="Customer",
                       label=f"Customer\n{bp}",
                       entity_id=bp,
                       color=NODE_COLORS["Customer"],
                       size=NODE_SIZES["Customer"],
                       title=f"Customer: {bp}")

    # ── 2. Sales Order nodes ───────────────────────────────────────────
    orders = conn.execute("""
        SELECT salesOrder, soldToParty, totalNetAmount,
               overallDeliveryStatus, transactionCurrency, creationDate
        FROM sales_order_headers
        LIMIT ?
    """, (limit,)).fetchall()

    for row in orders:
        so, party, amt, del_status, curr, cdate = row
        if not so:
            continue
        node_id = f"SO_{so}"
        G.add_node(node_id,
                   node_type="SalesOrder",
                   label=f"SO {so}",
                   entity_id=so,
                   color=NODE_COLORS["SalesOrder"],
                   size=NODE_SIZES["SalesOrder"],
                   title=f"Sales Order: {so}\nAmount: {amt} {curr}\nDelivery Status: {del_status}\nDate: {cdate}")

        # Edge: Customer → SalesOrder
        cust_node = f"CUST_{party}"
        if party and G.has_node(cust_node):
            G.add_edge(cust_node, node_id, label="PLACED", edge_type="PLACED")

    # ── 3. Delivery nodes via items ────────────────────────────────────
    deliveries = conn.execute("""
        SELECT DISTINCT
            odh.deliveryDocument,
            odi.referenceSDDocument,
            odh.overallGoodsMovementStatus,
            odh.overallPickingStatus,
            odh.shippingPoint,
            odh.creationDate
        FROM outbound_delivery_headers odh
        JOIN outbound_delivery_items odi
            ON odi.deliveryDocument = odh.deliveryDocument
        WHERE odi.referenceSDDocument IN (
            SELECT salesOrder FROM sales_order_headers LIMIT ?
        )
        LIMIT ?
    """, (limit, limit * 2)).fetchall()

    for row in deliveries:
        dd, so_ref, goods_status, pick_status, ship_pt, cdate = row
        if not dd:
            continue
        node_id = f"DEL_{dd}"
        G.add_node(node_id,
                   node_type="Delivery",
                   label=f"Delivery\n{dd}",
                   entity_id=dd,
                   color=NODE_COLORS["Delivery"],
                   size=NODE_SIZES["Delivery"],
                   title=f"Delivery: {dd}\nGoods Movement: {goods_status}\nPicking: {pick_status}\nShipping Point: {ship_pt}\nDate: {cdate}")

        # Edge: SalesOrder → Delivery
        so_node = f"SO_{so_ref}"
        if so_ref and G.has_node(so_node):
            G.add_edge(so_node, node_id, label="SHIPS_VIA", edge_type="SHIPS_VIA")

    # ── 4. Billing Document nodes via billing items ────────────────────
    billings = conn.execute("""
        SELECT DISTINCT
            bdh.billingDocument,
            bdh.totalNetAmount,
            bdh.transactionCurrency,
            bdh.accountingDocument,
            bdh.billingDocumentIsCancelled,
            bdh.creationDate,
            bdi.referenceSdDocument
        FROM billing_document_headers bdh
        JOIN billing_document_items bdi
            ON bdi.billingDocument = bdh.billingDocument
        WHERE bdi.referenceSdDocument IN (
            SELECT salesOrder FROM sales_order_headers LIMIT ?
        )
        LIMIT ?
    """, (limit * 2, limit * 2)).fetchall()

    for row in billings:
        bd, amt, curr, acc_doc, is_cancelled, cdate, del_doc = row
        if not bd:
            continue
        node_id = f"BILL_{bd}"
        is_cancelled_bool = str(is_cancelled).lower() in ("true", "1", "yes")
        color = NODE_COLORS["Cancellation"] if is_cancelled_bool else NODE_COLORS["BillingDoc"]

        G.add_node(node_id,
                   node_type="BillingDoc",
                   label=f"Invoice\n{bd}",
                   entity_id=bd,
                   color=color,
                   size=NODE_SIZES["BillingDoc"],
                   title=f"Billing Doc: {bd}\nAmount: {amt} {curr}\nAccounting Doc: {acc_doc}\nCancelled: {is_cancelled}\nDate: {cdate}")

        # Edge: Delivery → BillingDoc
        del_node = f"DEL_{del_doc}"
        if del_doc and G.has_node(del_node):
            G.add_edge(del_node, node_id, label="BILLED_AS", edge_type="BILLED_AS")

    # ── 5. Payment nodes ───────────────────────────────────────────────
    payments = conn.execute("""
        SELECT DISTINCT
            par.accountingDocument,
            par.amountInTransactionCurrency,
            par.transactionCurrency,
            par.customer,
            par.clearingDate,
            par.postingDate
        FROM payments_accounts_receivable par
        WHERE par.accountingDocument IN (
            SELECT accountingDocument FROM billing_document_headers LIMIT ?
        )
        LIMIT ?
    """, (limit * 2, limit * 2)).fetchall()

    for row in payments:
        acc_doc, amt, curr, cust, clear_date, post_date = row
        if not acc_doc:
            continue
        node_id = f"PAY_{acc_doc}"
        G.add_node(node_id,
                   node_type="Payment",
                   label=f"Payment\n{acc_doc}",
                   entity_id=acc_doc,
                   color=NODE_COLORS["Payment"],
                   size=NODE_SIZES["Payment"],
                   title=f"Payment\nAccounting Doc: {acc_doc}\nAmount: {amt} {curr}\nCustomer: {cust}\nCleared: {clear_date}")

        # Edge: BillingDoc → Payment
        billing_nodes = [n for n, d in G.nodes(data=True)
                         if d.get("node_type") == "BillingDoc"
                         and d.get("title", "").find(f"Accounting Doc: {acc_doc}") >= 0]
        for bn in billing_nodes:
            G.add_edge(bn, node_id, label="PAID_BY", edge_type="PAID_BY")

    conn.close()
    return G


def get_node_neighbors(G: nx.DiGraph, node_id: str) -> dict:
    """Return node data + immediate neighbors."""
    if node_id not in G:
        return {}
    data = dict(G.nodes[node_id])
    predecessors = [{"id": n, **G.nodes[n]} for n in G.predecessors(node_id) if n in G]
    successors = [{"id": n, **G.nodes[n]} for n in G.successors(node_id) if n in G]
    return {
        "node": {"id": node_id, **data},
        "incoming": predecessors,
        "outgoing": successors,
    }


def graph_summary(G: nx.DiGraph) -> dict:
    """Return high-level stats about the graph."""
    type_counts = {}
    for _, data in G.nodes(data=True):
        t = data.get("node_type", "Unknown")
        type_counts[t] = type_counts.get(t, 0) + 1
    return {
        "total_nodes": G.number_of_nodes(),
        "total_edges": G.number_of_edges(),
        "node_types": type_counts,
    }
