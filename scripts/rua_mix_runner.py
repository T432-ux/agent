"""Execute preregistered simulation panels. Keep task identities on the evaluator side."""

from rua_unified import evaluate as grid


def run(a, *, panels, manifest, inputs, play):
    if not a.model or not a.server or ("dev" in a.group and a.group != ["dev"]):
        raise ValueError("Choose a model and run development separately")
    if grid.checkpoint.verify(a.model, a.server) != grid.checkpoint.spec(a.model):
        raise ValueError("Mismatched deployment")
    reg = grid.read(a.protocol)["groups"] if a.protocol else {}
    pending = False
    for group in a.group:
        for split in panels(group):
            m = manifest(a.model, split)
            key = grid.key(a.model, split)
            if split != "dev" and grid.study.digest(m) != reg.get(key):
                raise ValueError("Unregistered panel or code changed")
            root = a.out / key
            resume = a.resume and root.exists()
            if resume:
                if grid.read(root / "manifest.json") != m:
                    raise ValueError("Resuming after a change")
                if all(
                    (root / f"{i:03}" / (n + ".json")).is_file()
                    for i in range(len(m["tasks"]))
                    for n in ("public", "trace", "judge")
                ):
                    continue
            start = grid.rua_runs.begin(root, m, resume)
            pending = True
            for i, t in enumerate(m["tasks"][start:], start):
                if inputs() != m["version"]["sources"]:
                    raise ValueError("Code changed during trial")
                folder = root / f"{i:03}"
                folder.mkdir()
                with grid.trial(folder, t) as e:
                    p = play(
                        t["language"],
                        m["version"]["profile"],
                        e.state,
                        e.photo,
                        e.advance,
                    )
                    grid.rua_runs.store(folder / "public.json", p)
                end = p["turns"][-1]["outcome"]
                print(
                    key,
                    i,
                    t["suite"],
                    t["index"],
                    t["state"],
                    [x["request"]["text"] for x in p["turns"]],
                    end["status"],
                    end["reason"],
                    len(e.trace),
                    e.privileged[-1]["native"],
                    flush=True,
                )
            if inputs() != m["version"]["sources"]:
                raise ValueError("Code changed during trial")
    if not pending:
        raise ValueError("All requested batches are complete")
