"""Version 2 launcher for the attested GAM worker and its comma-separated input."""

from pathlib import Path
from types import ModuleType


def main():
    worker = Path(__file__).resolve().with_name("ground_worker.py")
    legacy = ModuleType("jimu_ground_worker_v1")
    legacy.__file__ = str(worker)
    exec(compile(worker.read_bytes(), str(worker), "exec"), legacy.__dict__)

    serve = legacy.serve

    def serve_comma(server, torch, parse_native, ref):
        from grounding_anything.protocol import build_dense_bbox_prompt

        def validate(text):
            terms = text.split(", ")
            if any(not term or term != term.strip() or "," in term for term in terms):
                raise ValueError(
                    "expected nonblank GAM phrases separated by comma and space"
                )
            # Check phrase compatibility with the verified native grammar. The
            # worker still passes the original request text into model messages.
            parse_native(build_dense_bbox_prompt(terms))

        serve(server, torch, validate, ref)

    legacy.serve = serve_comma
    legacy.main()


if __name__ == "__main__":
    main()
