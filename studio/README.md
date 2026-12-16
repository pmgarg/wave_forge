# WaveForge Studio

A drag-and-drop editor for one WaveForge model file. The model JSON is the single source of
truth; the canvas is a view and an editor of it. Every check shown in the UI comes from the real
compiler through a small local service; nothing is validated in the browser.

![Canvas](docs/studio-canvas.png)
![Deployment tab on an illustrative pack](docs/studio-deployment.png)

## Run

```
wf studio examples/ref_waveform/model.json            # opens http://127.0.0.1:8765/
wf studio MODEL [--port 8765] [--host 127.0.0.1] [--no-browser] [--verbose]
```

`--port 0` picks a free port. The built UI in `studio/dist` is committed, so Node is not needed
to run the Studio. Work on a copy of a model you care about: Save rewrites the file (2-space
indent, trailing newline) and keeps the previous content in `<model>.bak`.

What the buttons do:

| Button | Effect |
| --- | --- |
| Save (Ctrl+S) | `PUT /api/model`: schema-check, then atomic write. A model with semantic errors is saved (so work in progress is not lost); a model that does not match the schema is not. |
| Validate | The compiler's diagnostics for the model as it is in the editor (also runs 250 ms after every edit). |
| Generate | Saves if needed, then generates the selected deployment into `<model dir>/out/<deployment>`; user code lives in `<model dir>/user`. |
| Build / Run | `wf build OUT [--strict]` and `wf run OUT --json`. The Output tab shows the exit code, the output tails and the per-process result tables. If the commands are not installed the result says so. |

Node positions are stored in `<model name>.layout.json` next to the model and never in the model.

## Rebuild the UI

```
cd studio
npm install        # once
npm run build      # type-check, then write studio/dist (commit the result)
npm run dev        # optional: Vite dev server; start `wf studio MODEL --no-browser` first, /api is proxied to port 8765
```

## Test

```
python3 -m pytest tests/studio -q
WF_STUDIO_UPDATE_SCREENSHOTS=1 python3 -m pytest tests/studio/test_studio_browser.py -q   # also rewrites studio/docs/*.png
```

The browser test drives the built UI with Playwright and Chromium and is skipped with a reason
when either is missing.

## Architecture in ten lines

1. `host/wf/service.py` is a standard-library HTTP server (`ThreadingHTTPServer`) bound to one model file; `host/wf/commands/studio.py` is the `wf studio` command.
2. It serves `studio/dist` and a JSON API: session, model, layout, validate, plan, transports, generate, build, run, file, tree, status.
3. Validation writes the posted model to a temporary file and calls `wf.compiler.validate_model_file`; the browser only displays the diagnostics.
4. Transport legality is a trial run of `wf.resolve.resolve` per candidate transport, so the reasons shown are the compiler's own; a pack-rule fallback is used only while the model does not resolve far enough.
5. Generate calls the compiler in process; Build and Run start `python -m wf build|run` as argv lists with a timeout and bounded output.
6. `src/studio.tsx` holds the state: an undo/redo history of model snapshots, the selection, the layout, and the latest diagnostics; every edit is one transaction on the model.
7. `src/modelOps.ts` contains the edits (add, rename and remove with their cascades); it applies no semantic rules.
8. `src/components/Canvas.tsx` renders instances and connections with @xyflow/react; nodes are tinted by the domain kind of the selected deployment.
9. Palette, Types, Inspector, Deployment and the bottom panel (Diagnostics, Output, Files, Model JSON) are plain React components over that state.
10. `library/components/*.json` are fragments (`messages`, `interfaces`, `component`) merged into the model when a library component is dropped on the canvas.

## Safety of the local service

- Binds to 127.0.0.1 by default; a non-loopback `--host` prints a warning.
- Requests whose `Host` header is not localhost, 127.0.0.1, [::1] or the bound address are refused (DNS-rebinding guard); a foreign `Origin` is refused.
- Every `PUT`/`POST` needs `Content-Type: application/json` and the per-session token from `GET /api/session`.
- JSON bodies are capped at 8 MiB and parsed strictly (no duplicate keys, no NaN).
- `GET /api/file` reads only inside `<model dir>/out` and `<model dir>/user`; traversal and symlinks are refused. Output directories must be inside `<model dir>/out`.
- No `shell=True`; subprocesses get argv lists and are killed with their process group on timeout.

There is no authentication beyond the token and no TLS: this is a single-user tool for a
developer machine, not a network service.

## Limits

- Board packs labelled illustrative (for example `zcu102`) describe structure only; the UI shows a banner because generated code for them has not run on hardware. Generated SCA output is SCA-targeting; nothing is certified or claimed to be compliant.
- Running on the host proves function, not timing.
- The "AI: off" chip is static. The Studio contains no AI feature and sends nothing to a language model.
- Integers above 2^53 in a model cannot be round-tripped by a browser; the Studio opens such a model read-only for saving.
- One model file per session; if the file changes on disk the UI offers to reload and refuses to overwrite silently.
