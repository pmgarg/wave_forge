// Small form controls. Text and number fields commit on blur or Enter (one undo step per
// edit, not per keystroke) and refuse to commit a value that fails their check.
import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import { ID_PATTERN } from "./types";
import type { Qualification } from "./types";

interface TextFieldProps {
  value: string;
  onCommit: (value: string) => void;
  check?: (value: string) => string | null;
  placeholder?: string;
  mono?: boolean;
  disabled?: boolean;
  testId?: string;
  ariaLabel?: string;
  className?: string;
  /** Called when the typed text was refused by `check` and the field went back to its value. */
  onReject?: (text: string, reason: string) => void;
}

export function TextField({ value, onCommit, check, placeholder, mono, disabled, testId, ariaLabel, className, onReject }: TextFieldProps) {
  const [text, setText] = useState(value);
  const [focused, setFocused] = useState(false);
  const skipBlur = useRef(false);
  useEffect(() => {
    if (!focused) setText(value);
  }, [value, focused]);
  const error = text !== value && check ? check(text) : null;
  const commit = () => {
    if (text === value) return;
    if (error) {
      onReject?.(text, error);
      setText(value);
      return;
    }
    onCommit(text);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.currentTarget.blur();
    } else if (event.key === "Escape") {
      skipBlur.current = true;
      setText(value);
      event.currentTarget.blur();
    }
    event.stopPropagation();
  };
  return (
    <span className={"field-wrap" + (className ? " " + className : "")}>
      <input
        className={"input" + (mono ? " mono" : "") + (error ? " invalid" : "")}
        value={text}
        placeholder={placeholder}
        disabled={disabled}
        spellCheck={false}
        aria-label={ariaLabel}
        aria-invalid={error ? true : undefined}
        title={error ?? undefined}
        data-testid={testId}
        onChange={(e) => setText(e.target.value)}
        onFocus={() => setFocused(true)}
        onBlur={() => {
          setFocused(false);
          if (skipBlur.current) skipBlur.current = false;
          else commit();
        }}
        onKeyDown={onKeyDown}
      />
      {error && focused ? <span className="field-error" role="alert">{error}</span> : null}
    </span>
  );
}

export function idCheck(taken: string[], what = "id") {
  return (value: string) => {
    if (!ID_PATTERN.test(value)) return "letters, digits and _ only; starts with a letter; at most 64 characters";
    if (taken.includes(value)) return `${what} '${value}' is already used`;
    return null;
  };
}

interface NumberFieldProps {
  value: number | undefined;
  onCommit: (value: number | undefined) => void;
  min?: number;
  max?: number;
  optional?: boolean;
  placeholder?: string;
  disabled?: boolean;
  testId?: string;
  ariaLabel?: string;
  parse?: (text: string) => { ok: true; value: number } | { ok: false; error: string };
}

export function NumberField({ value, onCommit, min, max, optional, placeholder, disabled, testId, ariaLabel, parse }: NumberFieldProps) {
  const shown = value === undefined ? "" : String(value);
  const check = (text: string): string | null => {
    const trimmed = text.trim();
    if (trimmed === "") return optional ? null : "a value is required";
    if (parse) {
      const parsed = parse(trimmed);
      return parsed.ok ? null : parsed.error;
    }
    if (!/^-?\d+$/.test(trimmed)) return "a whole number is required";
    const n = Number(trimmed);
    if (min !== undefined && n < min) return `at least ${min}`;
    if (max !== undefined && n > max) return `at most ${max}`;
    return null;
  };
  return (
    <TextField
      value={shown}
      mono
      check={check}
      placeholder={placeholder}
      disabled={disabled}
      testId={testId}
      ariaLabel={ariaLabel}
      className="numeric"
      onCommit={(text) => {
        const trimmed = text.trim();
        if (trimmed === "") onCommit(undefined);
        else if (parse) {
          const parsed = parse(trimmed);
          if (parsed.ok) onCommit(parsed.value);
        } else onCommit(Number(trimmed));
      }}
    />
  );
}

export interface Option { value: string; label?: string; disabled?: boolean; title?: string }

export function Select({ value, options, onChange, disabled, testId, ariaLabel, placeholder, invalid }: {
  value: string; options: Option[]; onChange: (value: string) => void; disabled?: boolean; testId?: string;
  ariaLabel?: string; placeholder?: string; invalid?: boolean;
}) {
  const known = options.some((o) => o.value === value);
  return (
    <select
      className={"input select" + (invalid || (!known && value !== "") ? " invalid" : "")}
      value={value}
      disabled={disabled}
      data-testid={testId}
      aria-label={ariaLabel}
      onChange={(e) => onChange(e.target.value)}
    >
      {!known ? <option value={value} disabled>{value === "" ? placeholder ?? "choose…" : `${value} (unknown)`}</option> : null}
      {options.map((o) => (
        <option key={o.value} value={o.value} disabled={o.disabled} title={o.title}>{o.label ?? o.value}</option>
      ))}
    </select>
  );
}

export function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="row">
      <span className="row-label" title={hint}>{label}</span>
      <span className="row-control">{children}</span>
    </label>
  );
}

export function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="section">
      <header className="section-head">
        <h3>{title}</h3>
        {actions ? <span className="section-actions">{actions}</span> : null}
      </header>
      {children}
    </section>
  );
}

export function QualBadge({ value }: { value: Qualification | undefined }) {
  if (!value) return null;
  return <span className={`badge qual-${value}`} title={QUAL_HELP[value]}>{value}</span>;
}

const QUAL_HELP: Record<Qualification, string> = {
  illustrative: "illustrative: structure only; generated code has not run on hardware",
  experimental: "experimental: runs in host simulation; functional evidence only, no timing claim",
  qualified: "qualified: the pack author states it was verified on the target",
};

export function Button({ children, onClick, disabled, kind, title, testId, small }: {
  children: ReactNode; onClick: () => void; disabled?: boolean; kind?: "primary" | "danger" | "ghost"; title?: string;
  testId?: string; small?: boolean;
}) {
  return (
    <button
      type="button"
      className={"btn" + (kind ? ` btn-${kind}` : "") + (small ? " btn-small" : "")}
      onClick={onClick}
      disabled={disabled}
      title={title}
      data-testid={testId}
    >
      {children}
    </button>
  );
}

export function RemoveButton({ onClick, title, disabled }: { onClick: () => void; title: string; disabled?: boolean }) {
  return (
    <button type="button" className="icon-btn" onClick={onClick} title={title} aria-label={title} disabled={disabled}>
      <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
        <path d="M3.5 3.5l9 9m0-9l-9 9" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
    </button>
  );
}
