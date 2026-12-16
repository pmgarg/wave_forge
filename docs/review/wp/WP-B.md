# WP-B: Events and logging (status: in progress)

Spec: `docs/review/06-sca41-gap-analysis.md`, section 4, WP-B; facility rows 17, 18, 40, 52-59.

## Hook for other packages (stable)

State events (C, any thread, no allocation; declared at the end of `runtime/include/wf/wf.h`):

```c
wf_status wf_event_publish_state(const char *producer_id, const char *source_id,
                                 wf_state_category category,   /* WF_SC_ADMINISTRATIVE_STATE_EVENT, ..._OPERATIONAL_..., ..._USAGE_... */
                                 wf_state_change from, wf_state_change to);  /* WF_SC_LOCKED .. WF_SC_BUSY */
wf_status wf_event_publish_component_change(const char *producer_id, wf_component_change change, /* WF_CC_ADDED/REMOVED */
                                            const char *component_id, const char *component_profile,
                                            uint32_t component_type /* CF::ComponentEnumType */, const void *object);
wf_status wf_logsvc_write(const char *producer_id, const char *producer_name, uint16_t level, const char *text);
wf_status wf_logl(uint16_t level, const char *producer_id, const char *fmt, ...);
```

`wf_app_set_admin_state`, `wf_app_set_operational_state`, `wf_app_allocate_capacity` and
`wf_app_deallocate_capacity` already publish a StateChangeEventType on IDM_Channel whenever the
state really changes, so code that goes through these functions needs no extra call.
Helpers: `wf_state_change_of_admin/operational/usage()` map the runtime enums.
