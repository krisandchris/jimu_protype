"""Emit canonical acceptance artifacts from physical offline adapter calls."""

import asyncio
import sys

from jimu.contracts import ExecutionIssue, OperationalMetadata
from jimu.contracts.canonical import canonical_bytes
from jimu.runtime.dispatch import Dispatch
from jimu.runtime.orchestrator import prepare_graph_plan, resume_delivery
from tests.graph_samples import graph_bundle
from tests.runtime.graph_host import Host
from tests.runtime.graph_scenarios import paired_release


async def replay(reverse):
    host = Host(graph_bundle(paired_release()), reverse=reverse)
    host.operations = OperationalMetadata(
        provider_request_id="supplier-b" if reverse else "supplier-a",
        duration_ms=99.0 if reverse else 2.0,
        wall_time="2070-01-03" if reverse else "2000-02-02",
    )
    matched_first = asyncio.Event()
    sequence = []
    first = "O1" if reverse else "O0"

    async def tool(req, reply):
        target = req.logical.payload.entry.target_instance_id
        if target:
            if target == first:
                sequence.append(target)
                matched_first.set()
            else:
                await matched_first.wait()
                sequence.append(target)
        return reply

    def trigger(req, reply):
        rows = list(reply.matched.matches)
        if reverse:
            rows.reverse()
        return reply.model_copy(
            update={"matched": reply.matched.model_copy(update={"matches": rows})}
        )

    host.override.update(n02=trigger, n05=tool)
    result = await host.run()
    assert result.execution_outcome == "evaluated" and result.rule_evaluation_count == 4
    assert sequence == [first, "O0" if reverse else "O1"]
    arc = result.archive
    dispatch = Dispatch(
        host.image, host.bundle, host.bound, host.registry, host.archive
    )
    evals = arc.plan.base.active_evaluations
    checked = prepare_graph_plan(
        dispatch,
        arc.matched,
        arc.plan.grounding_catalog,
        evaluations=list(reversed(evals)) if reverse else list(evals),
    )
    assert checked == arc.plan
    target_asts = []
    for receipt in arc.receipts:
        _, artifact = await host.archive.get_ast(
            (result.image_execution_id, receipt.target_instance_id)
        )
        target_asts.append(artifact.model_dump_json())
    wires = sorted(
        (
            req.key.logical_request_digest,
            host.archive.wires[req.key.logical_request_digest].decode(),
        )
        for req in host.requests
    )
    # Reverse completion order and vary telemetry, keeping supplier wires fixed.
    failing = Host(host.bundle, reverse=reverse)
    failing.operations = host.operations
    failing.override["n02"] = trigger
    mark = asyncio.Event()

    async def malformed(req, reply):
        if reverse:
            await mark.wait()
        else:
            mark.set()
        return reply.model_copy(update={"raw_text": "{"})

    async def fail_second(key, artifact):
        if key[1] == "O1":
            if reverse:
                mark.set()
            else:
                await mark.wait()
            raise OSError("test write failure")

    failing.override["n06"] = malformed
    failing.archive.on_put = fail_second
    failure = await failing.run()
    assert failure.code == "ARCHIVE_WRITE_FAILED" and failure.pending_target_ids == [
        "O1"
    ]
    cp = await failing.archive.load_checkpoint(failure.checkpoint_ref)
    failing.archive.on_put = None
    recovered = await resume_delivery(
        cp.checkpoint_ref,
        bound=failing.bound,
        registry=failing.registry,
        archive=failing.archive,
    )
    assert (
        recovered.failure_reason == "n06_json_parse_failed"
        and recovered.comparisons == []
    )
    issues = [
        ExecutionIssue(
            stage="n04", code="FIELD", source_ref="wire", details=[v], attempt_index=i
        )
        for i, v in [(2, "a"), (1, "x"), (1, "y"), (1, "x")]
    ]
    if reverse:
        issues.reverse()
    with_issues = type(arc).model_validate(arc.model_dump() | {"issues": issues})
    assert len(with_issues.issues) == 4
    return canonical_bytes(
        dict(
            bundle=host.bundle.model_dump_json(),
            plan=checked.model_dump_json(),
            requests=wires,
            artifacts=target_asts,
            success=result.model_dump_json(),
            archive=arc.model_dump_json(),
            failure=failure.model_dump_json(),
            checkpoint=cp.model_dump_json(),
            delivery_seal=(
                await failing.archive.load_delivery_seal(cp.image.image_execution_id)
            ).model_dump_json(),
            publication=(
                await failing.archive.publication(cp.image.image_execution_id)
            ).model_dump_json(),
            recovered=recovered.model_dump_json(),
            diagnostics=[i.model_dump_json() for i in with_issues.issues],
        )
    )


if __name__ == "__main__":
    network_calls = []

    def observe_network(event, _args):
        if event in (
            "socket.connect",
            "socket.bind",
            "socket.sendto",
            "socket.getaddrinfo",
        ):
            network_calls.append(event)
            raise RuntimeError("network I/O in offline graph replay")

    sys.addaudithook(observe_network)
    data = asyncio.run(replay("--reverse" in sys.argv))
    assert network_calls == []
    sys.stdout.buffer.write(data)
