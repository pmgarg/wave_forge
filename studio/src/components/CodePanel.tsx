import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api } from "../api";
import { useStudio } from "../studio";
import type { FileContent, FileEntry } from "../types";

type CodeTab = "api" | "user" | "tests" | "sca" | "registers";
const TAB_LABEL: Record<CodeTab, string> = { api: "API", user: "Your code", tests: "Tests", sca: "SCA", registers: "Registers" };
const TAB_NOTE: Record<CodeTab, string> = {
  api: "Generated component header: the functions your code implements and may call. Regenerated on every Generate.",
  user: "Your implementation and state files. Created once as skeletons, then never overwritten by Generate.",
  tests: "Your component test and the generated test harness.",
  sca: "SCA-targeting descriptors (SPD, SCD, PRF) and the adapter header. Not certified or claimed to be compliant.",
  registers: "Register map generated for the FPGA implementation (AXI-Lite).",
};

const C_KEYWORDS = "auto|bool|break|case|char|const|continue|default|do|double|else|enum|extern|float|for|goto|if|inline|int|long|register|return|short|signed|sizeof|static|struct|switch|typedef|union|unsigned|void|volatile|while|class|namespace|public|private|protected|virtual|override|template|typename|using|nullptr|true|false|uint8_t|uint16_t|uint32_t|uint64_t|int8_t|int16_t|int32_t|int64_t|size_t|module|endmodule|input|output|logic|wire|reg|assign|always_ff|always_comb|begin|end|parameter|localparam|package|endpackage|import|posedge|negedge|interface|sequence|attribute|in|out|oneway|octet";
const LANGS: Record<string, { pattern: RegExp; classes: string[] }> = {
  c: {
    pattern: new RegExp(`(/\\*[\\s\\S]*?\\*/|//[^\\n]*)|("(?:[^"\\\\\\n]|\\\\.)*")|(^[ \\t]*[#\`][a-z_]+)|\\b(${C_KEYWORDS})\\b|\\b(0x[0-9a-fA-F]+|\\d+(?:\\.\\d+)?[uUlLfF]*)\\b`, "gm"),
    classes: ["tok-comment", "tok-string", "tok-pre", "tok-kw", "tok-num"],
  },
  xml: {
    pattern: /(<!--[\s\S]*?-->)|("[^"\n]*")|(<\/?[A-Za-z_:][\w:.-]*|\/?>|<\?[\w-]+|\?>)|\b([A-Za-z_:][\w:.-]*)(?==)/g,
    classes: ["tok-comment", "tok-string", "tok-kw", "tok-pre"],
  },
  json: { pattern: /("(?:[^"\\\n]|\\.)*"(?=\s*:))|("(?:[^"\\\n]|\\.)*")|\b(true|false|null)\b|(-?\b\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b)/g, classes: ["tok-pre", "tok-string", "tok-kw", "tok-num"] },
  md: { pattern: /(^#{1,6} [^\n]*)|(`[^`\n]+`)|(^\|[-:| ]+\|$)/gm, classes: ["tok-kw", "tok-string", "tok-comment"] },
};
const LANG_OF: Record<string, string> = {
  c: "c", h: "c", cpp: "c", hpp: "c", cc: "c", sv: "c", svh: "c", v: "c", idl: "c", xml: "xml", json: "json", md: "md", tcl: "md", txt: "md", f: "md", csv: "md",
};

/** Light syntax colouring: comments, strings, keywords, numbers. A tokenizer by regular expression, not a parser. */
export function highlight(text: string, path: string): ReactNode[] {
  const lang = LANGS[LANG_OF[path.split(".").pop()?.toLowerCase() ?? ""] ?? ""];
  if (!lang || text.length > 300_000) return [text];
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  lang.pattern.lastIndex = 0;
  for (let match = lang.pattern.exec(text); match; match = lang.pattern.exec(text)) {
    if (match[0] === "") { lang.pattern.lastIndex += 1; continue; }
    const group = match.slice(1).findIndex((g) => g !== undefined);
    if (match.index > last) out.push(text.slice(last, match.index));
    out.push(<span key={key++} className={lang.classes[group] ?? ""}>{match[0]}</span>);
    last = match.index + match[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function CodePanel() {
  const studio = useStudio();
  const { model, selection, deployment, deploymentId, pack, outputState, filesVersion, dirty } = studio;
  const instance = selection?.kind === "instance" ? model.assembly.instances.find((i) => i.id === selection.id) : undefined;
  const component = instance?.component;
  const placement = instance ? deployment?.placements.find((p) => p.instance === instance.id) : undefined;
  const onFpga = pack?.domains?.find((d) => d.id === placement?.domain)?.kind === "fpga";
  const [tab, setTab] = useState<CodeTab>("api");
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [chosen, setChosen] = useState<string | null>(null);
  const [content, setContent] = useState<FileContent | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api.tree().then((result) => live && setFiles(result.files)).catch(() => live && setFiles([]));
    return () => { live = false; };
  }, [filesVersion]);

  const groups = useMemo(() => {
    const gen = `out/${deploymentId}/gen/`;
    const pick = (test: (path: string) => boolean) => files.map((f) => f.path).filter(test);
    const c = component ?? "";
    return {
      api: pick((p) => p.startsWith(`${gen}components/${c}/`)).sort((a, b) => Number(b.endsWith(`/${c}.h`)) - Number(a.endsWith(`/${c}.h`))),
      user: pick((p) => p.startsWith(`user/${c}/`) && !p.slice(`user/${c}/`.length).startsWith("test_")),
      tests: [...pick((p) => p.startsWith(`user/${c}/test_`)), ...pick((p) => p.startsWith(`${gen}tests/${c}/`))],
      sca: [...pick((p) => p.startsWith(`${gen}sca/${c}.`)), ...pick((p) => p.startsWith(`${gen}sca/components/${c}/`) && /\.(hpp|h)$/.test(p))],
      registers: pick((p) => p.startsWith(`${gen}fpga/${c}_regs.`) && /\.(md|json)$/.test(p)).sort((a, b) => Number(b.endsWith(".md")) - Number(a.endsWith(".md"))),
    } as Record<CodeTab, string[]>;
  }, [files, deploymentId, component]);
  const tabs: CodeTab[] = onFpga || groups.registers.length > 0 ? ["api", "user", "tests", "sca", "registers"] : ["api", "user", "tests", "sca"];
  const active: CodeTab = tabs.includes(tab) ? tab : "api";
  const list = groups[active];
  const path = chosen && list.includes(chosen) ? chosen : list[0] ?? null;

  useEffect(() => {
    if (!path) {
      setContent(null);
      setError(null);
      return undefined;
    }
    let live = true;
    setError(null);
    api.file(path).then((result) => live && setContent(result)).catch((err) => {
      if (!live) return;
      setContent(null);
      setError(String(err.message ?? err));
    });
    return () => { live = false; };
  }, [path, filesVersion]);
  const rendered = useMemo(() => (content && !content.binary ? highlight(content.content, content.path) : null), [content]);

  if (!instance) {
    return <div className="bottom-body" data-testid="code-panel"><div className="empty">Select a block on the canvas to see its generated API, your code, its tests and its SCA descriptors.</div></div>;
  }
  const stale = outputState?.generated && (outputState.stale || dirty);
  return (
    <div className="bottom-body code-panel" data-testid="code-panel">
      <div className="bottom-bar code-bar">
        <span className="mono code-subject">{instance.id}<span className="muted"> : {component}</span></span>
        <div className="seg" role="tablist">
          {tabs.map((id) => (
            <button type="button" role="tab" key={id} aria-selected={active === id} className={"seg-btn" + (active === id ? " on" : "")}
              onClick={() => { setTab(id); setChosen(null); }} data-testid={`code-tab-${id}`}>{TAB_LABEL[id]}<span className="seg-count">{groups[id].length}</span></button>
          ))}
        </div>
        <span className="code-files">
          {list.map((file) => (
            <button type="button" key={file} className={"file-chip mono" + (file === path ? " on" : "")} onClick={() => setChosen(file)} title={file}>{file.split("/").pop()}</button>
          ))}
        </span>
      </div>
      {!outputState?.generated ? (
        <div className="code-note warn" data-testid="code-note">
          Deployment <span className="mono">{deploymentId}</span> has not been generated yet.
          <button type="button" className="link-btn" onClick={() => void studio.generate()}>Generate now</button>
        </div>
      ) : stale ? (
        <div className="code-note warn" data-testid="code-note">
          The generated code is older than the model{dirty ? " (there are unsaved changes)" : ""}; what is shown may not match the canvas.
          <button type="button" className="link-btn" onClick={() => void studio.generate()}>Regenerate</button>
        </div>
      ) : null}
      <div className="code-view">
        {path ? <div className="files-path mono">{path} <span className="muted">· read-only · {TAB_NOTE[active]}</span></div> : null}
        {error ? <div className="problem code-pad">{error}</div> : null}
        {content && path ? (
          content.binary ? <div className="empty">Binary file.</div> : <pre className="log code" data-testid="code-content">{rendered}</pre>
        ) : !error ? (
          <div className="empty">
            {outputState?.generated
              ? active === "registers" ? "No register map: this component has no FPGA implementation in the generated output." : `No ${TAB_LABEL[active]} files for ${component} in out/${deploymentId}. ${TAB_NOTE[active]}`
              : `${TAB_NOTE[active]} Generate the deployment to create the files.`}
          </div>
        ) : null}
      </div>
    </div>
  );
}
