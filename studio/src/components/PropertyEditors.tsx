import { checkScalar } from "../modelOps";
import { NumberField, TextField } from "../widgets";
import { PROPERTY_KINDS } from "../types";
import type { Property, PropertyValue, Scalar, StructField } from "../types";

/** Text the schema accepts in a string property: printable ASCII without double quote, dollar, less-than, backslash. */
const PROPERTY_TEXT = /^[ !#%-;=-[\]-~]*$/;

export function checkPropertyText(text: string, maxLength: number | undefined): string | null {
  if (!PROPERTY_TEXT.test(text)) return "printable ASCII only, without \" $ < and \\";
  if (text.includes("/*") || text.includes("*/")) return "may not contain /* or */";
  if (maxLength !== undefined && text.length > maxLength) return `at most ${maxLength} characters`;
  return null;
}

export function formatValue(value: PropertyValue | undefined): string {
  if (value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return Object.entries(value).map(([k, v]) => `${k}=${String(v)}`).join(", ");
  return String(value);
}

/** Default of a property in the shape of a value: a struct's default is the defaults of its fields. */
export function defaultOf(property: Property): PropertyValue | undefined {
  if (property.type === "struct") {
    return Object.fromEntries((property.fields ?? []).filter((f) => f.default !== undefined).map((f) => [f.id, f.default as PropertyValue]));
  }
  return property.default;
}

/** Kinds given in the model, or the ones the compiler assumes from the access mode. */
export function kindsOf(property: Property): { kinds: string[]; implied: boolean } {
  if (property.kinds && property.kinds.length > 0) return { kinds: property.kinds, implied: false };
  return { kinds: property.access === "readonly" ? ["query"] : ["configure", "query"], implied: true };
}

export function PropertyMeta({ property }: { property: Property }) {
  const { kinds, implied } = kindsOf(property);
  const range = property.range;
  return (
    <div className="prop-meta">
      {kinds.map((kind) => (
        <span key={kind} className={"kind-chip kind-chip-" + kind + (implied ? " implied" : "")}
          title={implied ? `SCA property kind '${kind}', implied by the access mode` : `SCA property kind '${kind}'`}>{kind}</span>
      ))}
      {property.units ? <span className="muted" title="units">{property.units}</span> : null}
      {range && (range.min !== undefined || range.max !== undefined)
        ? <span className="muted" title="allowed range">{range.min ?? "…"} to {range.max ?? "…"}</span> : null}
    </div>
  );
}

/** Toggle chips for the kinds of a property (component editor). No chip chosen means "use the default for the access mode". */
export function KindsEditor({ property, onChange }: { property: Property; onChange: (kinds: string[] | undefined) => void }) {
  const chosen = new Set(property.kinds ?? []);
  const implied = new Set(kindsOf(property).implied ? kindsOf(property).kinds : []);
  return (
    <span className="prop-meta" role="group" aria-label={`kinds of ${property.id}`}>
      {PROPERTY_KINDS.map((kind) => (
        <button type="button" key={kind} aria-pressed={chosen.has(kind)}
          className={"kind-chip kind-chip-" + kind + (chosen.has(kind) ? "" : implied.has(kind) ? " implied" : " off")}
          title={chosen.has(kind) ? `kind '${kind}': click to remove` : implied.has(kind) ? `kind '${kind}' is implied by the access mode; click to state it` : `add kind '${kind}'`}
          onClick={() => {
            const next = new Set(chosen);
            if (next.has(kind)) next.delete(kind); else next.add(kind);
            onChange(next.size > 0 ? PROPERTY_KINDS.filter((k) => next.has(k)) : undefined);
          }}>{kind}</button>
      ))}
    </span>
  );
}

/** The declared range of a property, as a form message, or null when the number fits. */
function rangeProblem(range: Property["range"], value: number): string | null {
  if (!range) return null;
  if (range.min !== undefined && value < range.min) return `below the range ${range.min} to ${range.max ?? "…"}`;
  if (range.max !== undefined && value > range.max) return `above the range ${range.min ?? "…"} to ${range.max}`;
  return null;
}

/** A scalar value checked against its type, then against the property's range. */
function checkRanged(scalar: Scalar, range: Property["range"], text: string): { ok: true; value: number } | { ok: false; error: string } {
  const checked = checkScalar(scalar, text);
  if (!checked.ok) return checked;
  const problem = rangeProblem(range, checked.value);
  return problem ? { ok: false, error: problem } : checked;
}

function parseSequence(text: string, elem: Scalar, maxCount: number | undefined, range?: Property["range"]): { ok: true; value: PropertyValue[] } | { ok: false; error: string } {
  const parts = text.split(/[,\s]+/).filter((part) => part !== "");
  if (maxCount !== undefined && parts.length > maxCount) return { ok: false, error: `at most ${maxCount} elements` };
  const values: PropertyValue[] = [];
  for (const part of parts) {
    if (elem === "bool") {
      if (part !== "true" && part !== "false") return { ok: false, error: "elements are true or false" };
      values.push(part === "true");
    } else {
      const checked = checkRanged(elem, range, part);
      if (!checked.ok) return { ok: false, error: `'${part}': ${checked.error}` };
      values.push(checked.value);
    }
  }
  return { ok: true, value: values };
}

function FieldEditor({ field, value, onChange, testId }: {
  field: StructField; value: PropertyValue | undefined; onChange: (value: PropertyValue | undefined) => void; testId?: string;
}) {
  if (field.type === "bool") {
    const shown = Boolean(value ?? field.default);
    return <label className="check"><input type="checkbox" checked={shown} data-testid={testId} onChange={(e) => onChange(e.target.checked)} /><span>{String(shown)}</span></label>;
  }
  if (field.type === "string") {
    return <TextField value={typeof value === "string" ? value : ""} placeholder={String(field.default ?? "")} mono testId={testId}
      ariaLabel={`field ${field.id}`} check={(text) => checkPropertyText(text, field.max_length)} onCommit={(next) => onChange(next === "" ? undefined : next)} />;
  }
  const scalar = field.type;
  return <NumberField value={typeof value === "number" ? value : undefined} optional placeholder={String(field.default ?? "")} testId={testId}
    parse={(text) => checkScalar(scalar, text)} onCommit={onChange} ariaLabel={`field ${field.id}`} />;
}

/**
 * Editor for the value of one property on an instance: a number or checkbox for scalars, a text box for a
 * string, one small input per field for a struct, a comma-separated list for a sequence.
 * `onChange(undefined)` clears the override.
 */
export function ValueEditor({ property, value, onChange, testId, withDefaults }: {
  property: Property; value: PropertyValue | undefined; onChange: (value: PropertyValue | undefined) => void; testId?: string;
  /** Struct only: one line per field with its type and default beside the input (the Inspector's full-width form). */
  withDefaults?: boolean;
}) {
  if (property.type === "bool") {
    const shown = Boolean(value !== undefined ? value : property.default);
    return (
      <label className="check">
        <input type="checkbox" checked={shown} onChange={(e) => onChange(e.target.checked)} data-testid={testId} />
        <span>{String(shown)}</span>
      </label>
    );
  }
  if (property.type === "string") {
    return <TextField value={typeof value === "string" ? value : ""} placeholder={String(property.default ?? "")} mono testId={testId}
      ariaLabel={`value of ${property.id}`} check={(text) => checkPropertyText(text, property.max_length)}
      onCommit={(next) => onChange(next === "" ? undefined : next)} />;
  }
  if (property.type === "sequence") {
    const elem = property.elem ?? "u32";
    return <TextField value={Array.isArray(value) ? value.join(", ") : ""} placeholder={formatValue(property.default) || "comma-separated"} mono testId={testId}
      ariaLabel={`value of ${property.id}`}
      check={(text) => { const parsed = parseSequence(text, elem, property.max_count, property.range); return parsed.ok ? null : parsed.error; }}
      onCommit={(next) => {
        const parsed = parseSequence(next, elem, property.max_count, property.range);
        if (parsed.ok) onChange(next.trim() === "" ? undefined : parsed.value);
      }} />;
  }
  if (property.type === "struct") {
    const current = value !== undefined && typeof value === "object" && !Array.isArray(value) ? value : {};
    return (
      <div className={"struct-form" + (withDefaults ? " with-defaults" : "")} data-testid={testId}>
        {(property.fields ?? []).map((field) => (
          <label key={field.id} className="struct-field">
            <span className="mono" title={`${field.type}${field.max_length ? `, at most ${field.max_length} characters` : ""}`}>{field.id}</span>
            {withDefaults ? <span className="muted struct-field-type">{field.type}{field.max_length ? `, at most ${field.max_length}` : ""}</span> : null}
            {withDefaults ? <span className="mono muted struct-field-default" title="default">{formatValue(field.default)}</span> : null}
            <FieldEditor field={field} value={current[field.id]} testId={testId ? `${testId}-${field.id}` : undefined}
              onChange={(next) => {
                const merged = { ...current };
                if (next === undefined || next === field.default) delete merged[field.id]; else merged[field.id] = next;
                onChange(Object.keys(merged).length > 0 ? merged : undefined);
              }} />
          </label>
        ))}
      </div>
    );
  }
  const scalar = property.type;
  return <NumberField value={typeof value === "number" ? value : undefined} optional placeholder={String(property.default ?? "")}
    parse={(text) => checkRanged(scalar, property.range, text)} onCommit={onChange} ariaLabel={`override of ${property.id}`} testId={testId} />;
}
