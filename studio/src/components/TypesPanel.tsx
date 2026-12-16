import { useStudio } from "../studio";
import { renameInterface, renameMessage, uniqueId } from "../modelOps";
import { Button, NumberField, RemoveButton, Select, TextField, idCheck } from "../widgets";
import { FIELD_TYPES, SCALARS } from "../types";
import type { Field, FieldType, InterfaceStyle, Message, Scalar } from "../types";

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
  const users = model.interfaces.filter((i) => i.message === message.id).length;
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
          disabled={users > 0 || model.messages.length <= 1}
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
        <div className="iface-line iface-head muted"><span>id</span><span>style</span><span>carries</span><span>version</span><span /></div>
        {model.interfaces.map((iface, index) => {
          const users = model.components.reduce((n, c) => n + c.ports.filter((p) => p.interface === iface.id).length, 0);
          const messageOptions = model.messages.map((m) => ({ value: m.id }));
          const first = model.messages[0]?.id ?? "";
          return (
            <div className="iface-block" key={index} data-testid={`interface-${iface.id}`}>
              <div className="iface-line">
                <TextField
                  value={iface.id}
                  mono
                  ariaLabel="interface id"
                  check={idCheck(model.interfaces.filter((i) => i !== iface).map((i) => i.id), "interface")}
                  onCommit={(next) => edit((draft) => renameInterface(draft, iface.id, next))}
                />
                <Select value={iface.style ?? "push"} ariaLabel="interface style" testId={`interface-style-${iface.id}`}
                  options={[
                    { value: "push", label: "push", title: "one message, one way" },
                    { value: "request_reply", label: "request/reply", title: "a request and its reply" },
                    { value: "operations", label: "operations", title: "several named operations, each a request with an optional reply" },
                  ]}
                  onChange={(next) => edit((draft) => {
                    const target = draft.interfaces[index];
                    const seed = target.message ?? target.request ?? target.operations?.[0]?.request ?? first;
                    const reply = target.reply ?? target.operations?.[0]?.reply ?? seed;
                    delete target.message; delete target.request; delete target.reply; delete target.operations;
                    target.style = next as InterfaceStyle;
                    if (next === "push") target.message = seed;
                    else if (next === "request_reply") { target.request = seed; target.reply = reply; }
                    else target.operations = [{ id: "call", request: seed, reply }];
                  })} />
                {iface.style === "request_reply" ? (
                  <span className="iface-pair">
                    <Select value={iface.request ?? ""} ariaLabel="request message" options={messageOptions}
                      onChange={(next) => edit((draft) => { draft.interfaces[index].request = next; })} />
                    <span className="muted" title="reply">{"\u21c4"}</span>
                    <Select value={iface.reply ?? ""} ariaLabel="reply message" options={messageOptions}
                      onChange={(next) => edit((draft) => { draft.interfaces[index].reply = next; })} />
                  </span>
                ) : iface.style === "operations" ? (
                  <span className="muted small">{(iface.operations ?? []).length} operation{(iface.operations ?? []).length === 1 ? "" : "s"}, below</span>
                ) : (
                  <Select value={iface.message ?? ""} ariaLabel="interface message" options={messageOptions}
                    onChange={(next) => edit((draft) => { draft.interfaces[index].message = next; })} />
                )}
                <TextField value={iface.version} mono ariaLabel="interface version" check={semverCheck}
                  onCommit={(next) => edit((draft) => { draft.interfaces[index].version = next; })} />
                <RemoveButton
                  title={users ? `used by ${users} port${users === 1 ? "" : "s"}` : "remove interface"}
                  disabled={users > 0 || model.interfaces.length <= 1}
                  onClick={() => edit((draft) => { draft.interfaces.splice(index, 1); })}
                />
              </div>
              {iface.style === "operations" ? (
                <div className="iface-ops" data-testid={`interface-ops-${iface.id}`}>
                  {(iface.operations ?? []).map((op, opIndex) => (
                    <div className="iface-op" key={opIndex}>
                      <TextField value={op.id} mono ariaLabel="operation id"
                        check={idCheck((iface.operations ?? []).filter((o) => o !== op).map((o) => o.id), "operation")}
                        onCommit={(next) => edit((draft) => { draft.interfaces[index].operations![opIndex].id = next; })} />
                      <Select value={op.request} ariaLabel="request message" options={messageOptions}
                        onChange={(next) => edit((draft) => { draft.interfaces[index].operations![opIndex].request = next; })} />
                      <span className="muted">{"\u2192"}</span>
                      <Select value={op.reply ?? ""} ariaLabel="reply message" options={[{ value: "", label: "no reply" }, ...messageOptions]}
                        onChange={(next) => edit((draft) => {
                          const target = draft.interfaces[index].operations![opIndex];
                          if (next) target.reply = next; else delete target.reply;
                        })} />
                      <RemoveButton title="remove operation" disabled={(iface.operations ?? []).length <= 1}
                        onClick={() => edit((draft) => { draft.interfaces[index].operations!.splice(opIndex, 1); })} />
                    </div>
                  ))}
                  <button type="button" className="link-btn" onClick={() => edit((draft) => {
                    const ops = (draft.interfaces[index].operations ??= []);
                    ops.push({ id: uniqueId("operation", ops.map((o) => o.id)), request: first });
                  })}>Add operation</button>
                </div>
              ) : null}
            </div>
          );
        })}
        <div className="muted types-note">
          A push interface carries one message one way: a uses port sends, a provides port receives. A request/reply interface
          carries a request and its reply; an operations interface has several named operations, each with a request and an
          optional reply. On those, the uses port calls and the provides port serves; handlers are written per operation.
        </div>
      </div>
    </div>
  );
}
