# FIX-SCA: review 05 findings S-13, S-12, S-08, S-04 (remainder), S-09 (remainder)

Status: work in progress (updated as each finding is done). Everything is SCA 4.1-aligned design
work; nothing was assessed. Requirement ids are from the official SCA 4.1 text
(third_party/sca41-official, git-ignored); no text of it is copied here.

## S-13 component identifier: FIXED

- `wf_sca::Resource` stores its `CF::ComponentIdentifier::identifier` in its own fixed array
  (`WF_SCA_IDENTIFIER_MAX`, default 160 octets, static storage, no heap): `setIdentifier`,
  `assignApplicationIdentifier`, `instanceId()` (the runtime id) and `identifiedBy()` (instance id,
  identifier or `<instance>:<anything>`). Until an identifier is assigned, `identifier()` is the
  instance id.
- `ApplicationFactory::create()` asks the component's `ApplicationComponentFactory` for the Component
  Identifier `<componentinstantiation id>:<create() name>` (SCA77). The factory copies it into its own
  static table (`ids_`), returns it in the `ComponentType` (SCA387, SCA388) and assigns it to the
  component's adapter. `deployedComponents()` and `COMPONENTS_ID` carry it.
- A device keeps its DCD componentinstantiation id (SCA442, SCA449), which is its instance id.
- Lookups accept both forms: `Node::findComponent`, the factory, the process assembly's `find`,
  `wf_sca::ApplicationManager::adapter`; `getComponents` reports the adapter's identifier.
- CORBA: the server (which deploys the application) assigns `<instance>:<application name>` to each
  application component; `WFRemote::ComponentEntry.identifier` stays the instance id; the client checks
  the SCA77 form.

## S-12 thread safety: FIXED (adapters); facade stays single-thread (documented)

- No SCA 4.1 requirement limits a component to one caller; the OE is multi-threaded and clients
  may be distributed (section 2.2.1). Each `wf_sca::Resource` serialises initialize, releaseObject,
  started, start, stop, configure, query, runTest, connectUsesPorts, disconnectPorts,
  getProvidesPorts and lastRuntimeStatus through a gate made of the OSAL short lock and binary event
  (`wf/wf_osal.h`: pthread mutex on POSIX, critical section on FreeRTOS). The short lock is held only
  around the busy flag, never across the runtime call or a user handler (OSAL rule). The B1 start/stop
  sequence counter is atomic.
- CORBA server's global lock kept: it also covers what spans components (application start/stop with
  the execution contexts and the heap freeze, the servant table, the server's state).

## S-04 remainder: FIXED

- `sca_mapping.md`: "Per-component interface (`<Module>::Components::<Component>`)" is Supported and
  says it inherits the six base interfaces one by one; `CF::ResourceComponent` has its own row,
  "Not supported", WaveForge-defined, not an SCA 4.1 type (only deleted draft requirements SCA38 and
  SCA39 name it). README says the same about `CF_base.idl`.
- Concepts: a CPU domain is a node with a device manager, one DCD and an `ExecutableDevice`;
  `hostcollocation` only says that its instances run on one host.

## Tests (so far)

- `pytest tests/sca/test_sca_identifier_threads.py -q`: 7 passed (generation checks; a C++ program,
  built normally and with `-fsanitize=thread`, drives one adapter from two threads 2 x 2000 rounds of
  configure / query / start / started / stop: no refusal, no overlap of the component's handlers, no
  TSan report; checked to fail, with TSan exit 66, when the gate is disabled).
- `tests/sca/test_sca_reports.py::test_mapping_states_the_component_interface_and_the_cpu_domain_correctly`.
- `tests/sca_framework/test_fw_demo.py`, `test_fw_factories.py`: the identifier steps expect the SCA77 form.

## S-08, S-09: in progress
