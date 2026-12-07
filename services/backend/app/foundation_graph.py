"""Human-reviewed dependency graph snapshots. Publishing copies verified edges only."""

from psycopg.types.json import Jsonb

from .foundation_refs import References, document, invalid, no_cycles, now, save_version
from .store import Problem, checked


def node(ref):
    return ref["kind"], ref["version_id"], ref["id"]


def validate_edges(refs, edges):
    seen = set()
    identifiers = set()
    containers = {}
    for edge in edges:
        a, b = edge["from_ref"], edge["to_ref"]
        relation = edge["relation_type"]
        left, right = node(a), node(b)
        if edge["edge_id"] in identifiers:
            invalid("DUPLICATE_EDGE", "Edge IDs must be unique within the graph.")
        identifiers.add(edge["edge_id"])
        key = (left, right, relation, edge["scope"].strip(), tuple(sorted(edge["trigger_fields"])))
        if key in seen:
            invalid("DUPLICATE_EDGE", "This relationship and trigger already exist for this scope.")
        seen.add(key)
        if left == right:
            invalid("SELF_REFERENCE", "A dependency must link two distinct typed targets.")
        if relation == "located_in":
            containers.setdefault(left, set()).add(right)
        row_targets = set()
        for ref in (a, b):
            target = refs.resolve(ref)
            if ref["kind"] in ("document_row", "procurement_item"):
                row_targets.add((ref["version_id"], target["row"]))
        kinds = {a["kind"], b["kind"]}
        if relation == "quantity_link" and "document_row" not in kinds:
            invalid(
                "INVALID_QUANTITY_LINK", "A quantity link must reference its source document row."
            )
        if relation == "procurement_link" and "procurement_item" not in kinds:
            invalid("INVALID_PROCUREMENT_LINK", "A procurement link must reference its order item.")
        for requirement in edge["requirement_ids"]:
            refs.local("requirement", requirement)
        for rule in edge["rule_ids"]:
            refs.local("rule", rule)
        for pin in edge["evidence"]:
            anchor = refs.pin(pin)
            if row_targets and anchor["locator_type"] in ("csv_row", "csv_cell"):
                source_row = refs.csv_row(pin)
                row_targets.discard((pin["source_version_id"], source_row[0]))
        if row_targets:
            invalid(
                "EDGE_EVIDENCE_MISMATCH",
                "Pin the original version, hash and row of each document target.",
            )
    no_cycles(containers, "CONTAINMENT_CYCLE")


def persist(db, project, actor, version_id, parent, cid, manifest_id, status, edges):
    validate_edges(References(db, project, context_id=cid, manifest_id=manifest_id), edges)
    value = save_version(
        db,
        project,
        "dependency_graph_versions",
        "DependencyGraphVersion",
        "graph_version_id",
        {
            "graph_version_id": version_id,
            "parent_graph_version_id": parent,
            "review_context_id": cid,
            "source_manifest_version_id": manifest_id,
            "status": status,
            "created_by": actor,
            "created_at": now(),
            "edges": edges,
        },
        parent_id=parent,
        context_id=cid,
        manifest_id=manifest_id,
        status=status,
    )
    with db.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO dependency_edges(project_id,graph_id,id,review_status,document) VALUES (%s,%s,%s,%s,%s)",
            [(project, version_id, e["edge_id"], e["review_status"], Jsonb(e)) for e in edges],
        )
    return value


def create(db, p, actor, body):
    checked("CreateDependencyGraph", body)
    edges = [
        {**e, "review_status": "candidate", "reviewer": None, "reviewed_at": None}
        for e in body["edges"]
    ]
    return persist(
        db,
        p,
        actor,
        body["graph_version_id"],
        None,
        body["review_context_id"],
        body["source_manifest_version_id"],
        "draft",
        edges,
    )


def draft(db, p, identifier):
    graph = document(db, p, "dependency_graph_versions", identifier)
    if graph["status"] != "draft":
        raise Problem(
            409, "GRAPH_ALREADY_PUBLISHED", "Start from a draft to change review decisions."
        )
    return graph


def review(db, p, actor, graph_id, body):
    checked("ReviewDependencyGraph", body)
    graph = draft(db, p, graph_id)
    changes = {v["edge_id"]: v["review_status"] for v in body["decisions"]}
    if len(changes) != len(body["decisions"]) or changes.keys() - {
        e["edge_id"] for e in graph["edges"]
    }:
        invalid(
            "INVALID_GRAPH_DECISION", "Each decision must identify a distinct edge in this draft."
        )
    timestamp = now()
    edges = [
        {**e, "review_status": changes[e["edge_id"]], "reviewer": actor, "reviewed_at": timestamp}
        if e["edge_id"] in changes
        else e
        for e in graph["edges"]
    ]
    return persist(
        db,
        p,
        actor,
        body["graph_version_id"],
        graph_id,
        graph["review_context_id"],
        graph["source_manifest_version_id"],
        "draft",
        edges,
    )


def publish(db, p, actor, graph_id, body):
    checked("PublishDependencyGraph", body)
    graph = draft(db, p, graph_id)
    edges = [e for e in graph["edges"] if e["review_status"] == "verified"]
    if not edges:
        raise Problem(
            409, "NO_VERIFIED_EDGES", "Verify at least one relationship before publication."
        )
    return persist(
        db,
        p,
        actor,
        body["graph_version_id"],
        graph_id,
        graph["review_context_id"],
        graph["source_manifest_version_id"],
        "published",
        edges,
    )
