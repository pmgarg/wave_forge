import { useStudio } from "../studio";
import { editInterface, interfacesUsingMessage, renameInterface, renameMessage, uniqueId } from "../modelOps";
import { STREAM_SAMPLE_TYPES, checkBlockSamples, checkSampleRate, onlyStreams, setInterfaceStyle, streamBlockId, streamProblems } from "../modelOps";   // XCVR2 hook
import { Button, NumberField, RemoveButton, Select, TextField, idCheck } from "../widgets";
import { FIELD_TYPES, SCALARS } from "../types";
import type { Field, FieldType, Interface, InterfaceStyle, Message, Scalar } from "../types";

const semverCheck = (value: string) => (/^[0-9]+\.[0-9]+\.[0-9]+$/.test(value) ? null : "use MAJOR.MINOR.PATCH");

function retype(field: Field, type: FieldType): void {
  field.type = type;
  delete field.max_bytes;
  delete field.elem;
  delete field.count;
  if (type === "bytes") field.max_bytes = 64;
  if (type === "array") {
    field.elem = "u8";
    field.count = 4;
  }
}

function MessageCard({ message, index }: { message: Message; index: number }) {
  const studio = useStudio();
  const { model, edit } = studio;
  // A message is in use when any interface pushes it or carries it as a request or a reply.
  const users = interfacesUsingMessage(model, message.id).length;
  const withField = (fieldIndex: number, fn: (field: Field) => void) =>
    edit((draft) => fn(draft.messages[index].fields[fieldIndex]));
  return (
    <div className="type-card" data-testid={`message-${message.id}`}>
      <div className="type-card-head">
        <TextField
          value={message.id}
          mono
          ariaLabel="message id"
          check={idCheck(model.messages.filter((m) => m !== message).map((m) => m.id), "message")}
          onCommit={(next) => edit((draft) => renameMessage(draft, message.id, next))}
        />
        <TextField value={message.version} mono ariaLabel="message version" className="narrow" check={semverCheck}
          onCommit={(next) => edit((draft) => { draft.messages[index].version = next; })} />
        <RemoveButton
          title={users ? `used by ${users} interface${users === 1 ? "" : "s"}` : "remove message"}
          disabled={users > 0 || (model.messages.length <= 1 && !onlyStreams(model))}   // XCVR2 hook: no message needed when all are streams
          onClick={() => edit((draft) => { draft.messages.splice(index, 1); })}
        />
      </div>
      <div className="field-grid">
        <div className="field-line field-head muted"><span>field</span><span>type</span><span>size</span><span /></div>
        {message.fields.map((field, fieldIndex) => (
          <div className="field-line" key={fieldIndex}>
            <TextField
              value={field.id}
              mono
              ariaLabel="field id"
              check={idCheck(message.fields.filter((f) => f !== field).map((f) => f.id), "field")}
              onCommit={(next) => withField(fieldIndex, (f) => { f.id = next; })}
            />
            <Select
              value={field.type}
              ariaLabel="field type"
              options={FIELD_TYPES.map((t) => ({ value: t }))}
              onChange={(next) => withField(fieldIndex, (f) => retype(f, next as FieldType))}
            />
            {field.type === "bytes" ? (
              <NumberField value={field.max_bytes} min={1} max={65535} ariaLabel="max bytes" placeholder="max"
                onCommit={(next) => withField(fieldIndex, (f) => { f.max_bytes = next ?? 1; })} />
            ) : field.type === "array" ? (
              <NumberField value={field.count} min={1} max={65535} ariaLabel="element count" placeholder="count"
                onCommit={(next) => withField(fieldIndex, (f) => { f.count = next ?? 1; })} />
            ) : (
              <span className="field-size muted">{field.type === "bool" ? "1 byte" : `${parseInt(field.type.slice(1), 10) / 8} B`}</span>
            )}
            <RemoveButton title="remove field" disabled={message.fields.length <= 1}
              onClick={() => edit((draft) => { draft.messages[index].fields.splice(fieldIndex, 1); })} />
            {field.type === "array" ? (
              <label className="field-elem">
                <span className="muted">elements of</span>
                <Select value={field.elem ?? "u8"} ariaLabel="element type" options={SCALARS.map((t) => ({ value: t }))}
                  onChange={(next) => withField(fieldIndex, (f) => { f.elem = next as Scalar; })} />
              </label>
            ) : null}
          </div>
        ))}
      </div>
      <div className="type-card-foot">
        <button type="button" className="link-btn" onClick={() => edit((draft) => {
          const fields = draft.messages[index].fields;
          fields.push({ id: uniqueId("field", fields.map((f) => f.id)), type: "u32" });
        })}>Add field</button>
        <span className="muted" title="bytes: maximum length in bytes; array: number of elements">size column: max bytes or count</span>
      </div>
    </div>
  );
}

/** One interface: id and version, its style, then what it carries (message, request and reply, or operations). */
function InterfaceCard({ index }: { index: number }) {
  const studio = useStudio();
  const { model, edit } = studio;
  const iface = model.interfaces[index];
  const users = model.components.reduce((n, c) => n + c.ports.filter((p) => p.interface === iface.id).length, 0);
  const messageOptions = model.messages.map((m) => ({ value: m.id }));
  const first = model.messages[0]?.id ?? "";
  // Every change goes through editInterface so the port handlers of the components using it follow.
  const change = (fn: (target: Interface) => void, renamed?: Record<string, string>) =>
    edit((draft) => editInterface(draft, draft.interfaces[index].id, fn, renamed));
  const ops = iface.operations ?? [];
  return (
    <div className="type-card iface-card" data-testid={`interface-${iface.id}`}>
      <div className="type-card-head">
        <TextField
          value={iface.id}
          mono
          ariaLabel="interface id"
          check={idCheck(model.interfaces.filter((i) => i !== iface).map((i) => i.id), "interface")}
          onCommit={(next) => edit((draft) => renameInterface(draft, iface.id, next))}
        />
        <TextField value={iface.version} mono ariaLabel="interface version" className="narrow" check={semverCheck}
          onCommit={(next) => edit((draft) => { draft.interfaces[index].version = next; })} />
        <RemoveButton
          title={users ? `used by ${users} port${users === 1 ? "" : "s"}` : "remove interface"}
          disabled={users > 0 || model.interfaces.length <= 1}
          onClick={() => edit((draft) => { draft.interfaces.splice(index, 1); })}
        />
      </div>
      <label className="iface-row"><span className="cap">style</span>
        <Select value={iface.style ?? "push"} ariaLabel="interface style" testId={`interface-style-${iface.id}`}
          options={[
            { value: "push", label: "push (one message, one way)", title: "one message, one way" },
            { value: "request_reply", label: "request/reply", title: "a request and its reply" },
            { value: "operations", label: "operations", title: "several named operations, each a request with an optional reply" },
            { value: "stream", label: "stream (sample blocks, one way)", title: "baseband sample blocks one way; the message <interface>Block is generated" },   // XCVR2 hook
          ]}
          onChange={(next) => change((target) => setInterfaceStyle(target, next as InterfaceStyle, first))} /></label>
      {iface.style === "stream" ? (   // XCVR2 hook: sample type, block size and rate; the message is generated
        <div className="iface-stream" data-testid={`interface-stream-${iface.id}`}>
          <label className="iface-row"><span className="cap">samples</span>
            <Select value={iface.sample_type ?? ""} ariaLabel="sample type" testId={`interface-sample-type-${iface.id}`}
              options={STREAM_SAMPLE_TYPES.map((s) => ({ value: s }))}
              onChange={(next) => change((target) => { target.sample_type = next as Interface["sample_type"]; })} /></label>
          <label className="iface-row"><span className="cap">block</span>
            <NumberField value={iface.block_samples} ariaLabel="samples per block" testId={`interface-block-samples-${iface.id}`} parse={checkBlockSamples}
              onCommit={(next) => change((target) => { if (next !== undefined) target.block_samples = next; })} /></label>
          <label className="iface-row"><span className="cap">rate Hz</span>
            <NumberField value={iface.rate_hz} ariaLabel="sample rate" testId={`interface-rate-${iface.id}`} parse={checkSampleRate}
              onCommit={(next) => change((target) => { if (next !== undefined) target.rate_hz = next; })} /></label>
          <div className="muted" data-testid={`interface-stream-message-${iface.id}`}>message {streamBlockId(iface)} (generated)</div>
          {streamProblems(model, iface).map((problem) => <div className="binding-problem" key={problem} data-testid={`interface-stream-problem-${iface.id}`}>{problem}</div>)}
        </div>
      ) : iface.style === "request_reply" ? (
        <>
          <label className="iface-row"><span className="cap">request</span>
            <Select value={iface.request ?? ""} ariaLabel="request message" testId={`interface-request-${iface.id}`} options={messageOptions}
              onChange={(next) => change((target) => { target.request = next; })} /></label>
          <label className="iface-row"><span className="cap">reply</span>
            <Select value={iface.reply ?? ""} ariaLabel="reply message" testId={`interface-reply-${iface.id}`} options={messageOptions}
              onChange={(next) => change((target) => { target.reply = next; })} /></label>
        </>
      ) : iface.style === "operations" ? (
        <div className="iface-ops" data-testid={`interface-ops-${iface.id}`}>
          {ops.map((op, opIndex) => (
            <div className="iface-op" key={opIndex} data-testid={`operation-${iface.id}-${op.id}`}>
              <div className="iface-op-head">
                <TextField value={op.id} mono ariaLabel="operation id"
                  check={idCheck(ops.filter((o) => o !== op).map((o) => o.id), "operation")}
                  onCommit={(next) => change((target) => { target.operations![opIndex].id = next; }, { [op.id]: next })} />
                <RemoveButton title="remove operation" disabled={ops.length <= 1}
                  onClick={() => change((target) => { target.operations!.splice(opIndex, 1); })} />
              </div>
              <div className="iface-op-msgs">
                <Select value={op.request} ariaLabel="request message" options={messageOptions}
                  onChange={(next) => change((target) => { target.operations![opIndex].request = next; })} />
                <span className="muted" title="reply">{"\u2192"}</span>
                <Select value={op.reply ?? ""} ariaLabel="reply message" options={[{ value: "", label: "no reply" }, ...messageOptions]}
                  onChange={(next) => change((target) => {
                    const op2 = target.operations![opIndex];
                    if (next) op2.reply = next; else delete op2.reply;
                  })} />
              </div>
            </div>
          ))}
          <button type="button" className="link-btn" data-testid={`add-operation-${iface.id}`} onClick={() => change((target) => {
            const list = (target.operations ??= []);
            list.push({ id: uniqueId("operation", list.map((o) => o.id)), request: first });
          })}>Add operation</button>
        </div>
      ) : (
        <label className="iface-row"><span className="cap">message</span>
          <Select value={iface.message ?? ""} ariaLabel="interface message" testId={`interface-message-${iface.id}`} options={messageOptions}
            onChange={(next) => change((target) => { target.message = next; })} /></label>
      )}
      <div className="type-card-foot"><span className="muted">{users ? `used by ${users} port${users === 1 ? "" : "s"}` : "not used by any port yet"}</span></div>
    </div>
  );
}

export function TypesPanel() {
  const studio = useStudio();
  const { model, edit } = studio;
  return (
    <div className="types" data-testid="types-panel">
      <div className="panel-section-head">
        <span>Messages</span>
        <Button small testId="add-message" onClick={() => edit((draft) => {
          draft.messages.push({ id: uniqueId("Message", draft.messages.map((m) => m.id)), version: "1.0.0", fields: [{ id: "value", type: "u32" }] });
        })}>Add message</Button>
      </div>
      <div className="types-list">
        {model.messages.map((message, index) => <MessageCard key={index} message={message} index={index} />)}
      </div>
      <div className="panel-section-head">
        <span>Interfaces</span>
        <Button small testId="add-interface" onClick={() => edit((draft) => {
          draft.interfaces.push({
            id: uniqueId("Interface", draft.interfaces.map((i) => i.id)), version: "1.0.0", style: "push",
            message: draft.messages[0]?.id ?? "",
          });
        })}>Add interface</Button>
      </div>
      <div className="types-list">
        {model.interfaces.map((_iface, index) => <InterfaceCard key={index} index={index} />)}
        <div className="muted types-note">
          A push interface carries one message one way: a uses port sends, a provides port receives. A request/reply interface
          carries a request and its reply; an operations interface has several named operations, each with a request and an
          optional reply. On those, the uses port calls and the provides port serves; handlers are written per operation.
          A stream interface carries blocks of baseband samples one way; WaveForge generates its message
          (&lt;interface&gt;Block, with the sample time and a count of 1 to the block size).
        </div>
      </div>
    </div>
  );
}
