# FlowBridge specification

FlowBridge is a lightweight HTTP proxy for JSON webhooks. It receives events on one endpoint, decides by their content whether to pass them on, picks a destination from a field of the event, forwards the request there and returns the destination's response to the caller unchanged. One YAML file configures it, and it keeps no data between requests apart from in-memory counters. It is meant for a trusted single machine: it has no authentication and no TLS of its own, so how it is deployed decides who can reach it (section 12).

Every requirement below has an identifier, such as `FLT-3`, and at least one test that names it.

## 1. Running

- **RUN-1** `flowbridge --config <path>` loads the configuration and serves HTTP on `server.host` and `server.port`, in one process that handles up to `server.threads` requests at once.
- **RUN-2** `flowbridge --config <path> --validate-only` loads and validates the configuration, logs the result (section 10) and exits with code 0 when the configuration is valid and 1 when it is not.
- **RUN-3** Apart from `--help`, the command line takes no other options and no positional arguments; everything else, the log level included, comes from the configuration file. Wrong usage exits with code 2.
- **RUN-4** The configuration is read and validated once, before the server starts. A change takes effect after a restart.
- **RUN-5** When the configuration file is missing, is not valid YAML or breaks a rule of section 2, FlowBridge does not start. It logs a `CONFIG_ERROR` entry that names the problem and where it is, as a key path with list indices (such as `routes[0].mappings`) and, for a YAML error, the line and column counted from 1, and exits with code 1.
- **RUN-6** On SIGTERM, FlowBridge stops accepting connections, lets the requests in progress finish within `general.route_timeout` plus 5 seconds, and exits with code 0.
- **RUN-7** Configuration values are taken literally: environment variables are not expanded.
- **RUN-8** The container image runs FlowBridge as a non-root user with a numeric UID, with the configuration at `/etc/flowbridge/config.yaml`, mounted when the container starts. Its entry point has the exec form, so signals reach the server, and it runs with a read-only root filesystem.

## 2. Configuration

An example:

```yaml
general:
  route_timeout: 2              # seconds for the whole forward, at most 10

server:
  host: 0.0.0.0                 # inside a container; the default is 127.0.0.1
  port: 8000
  threads: 8
  log_level: info
  allowed_hosts: [flowbridge]   # Host names callers use, besides the loopback ones
  max_body_bytes: 1048576

filtering:
  default_action: drop          # what happens when the rule set does not pass
  conditions:
    logic: AND
    rules:
      - field: type
        operator: in
        value: [task.completed, task.failed]
      - field: task.queue
        operator: not_equals
        value: scratch

routes:
  - field: type
    mappings:
      task.completed: http://worker-a.example.net/hooks/completed
      task.failed: http://worker-b.example.net/hooks/failed
```

| Key | Value | Required (default) | Meaning |
|---|---|---|---|
| `general.route_timeout` | number above 0 and at most 10, in seconds | yes | deadline for one forward ([FWD-6](#7-forwarding)) |
| `server.host` | host name or IP address | no (`127.0.0.1`) | address to listen on; in a container, an address of the container's own network namespace |
| `server.port` | 1–65535 | no (`8000`) | port to listen on |
| `server.threads` | whole number ≥ 1 | no (`8`) | requests handled at once |
| `server.log_level` | `debug`, `info`, `warning` or `error` | no (`info`) | lowest level that is logged |
| `server.allowed_hosts` | list of host names | no (empty) | `Host` values accepted besides `localhost`, `127.0.0.1` and `[::1]` ([HTTP-8](#3-http-interface)) |
| `server.max_body_bytes` | whole number ≥ 1 | no (`1048576`) | largest body accepted ([ACC-3](#4-accepting-an-event)) |
| `filtering.default_action` | `drop` or `pass` | no (`drop`) | outcome when the rule set does not pass |
| `filtering.conditions.logic` | `AND` or `OR` | yes | how the rules combine |
| `filtering.conditions.rules` | list of rules, possibly empty | yes | the rules |
| `rules[].field` | field path | yes | the event field the rule reads |
| `rules[].operator` | one of the operators in section 5 | yes | the comparison |
| `rules[].value` | as the operator requires | yes | what the field is compared with |
| `routes` | non-empty list of routes | yes | how a destination is chosen |
| `routes[].field` | field path | yes | the event field the route reads |
| `routes[].mappings` | non-empty map from a value to a URL | yes | the destinations |

- **CFG-1** The sections `general`, `filtering` and `routes` are required; `server` may be left out, and so may any key the table marks as not required.
- **CFG-2** A key the table does not list is an error at any level, except inside `routes[].mappings`, whose keys are data.
- **CFG-3** Every value must fit the table. A rule's value must suit its operator: a non-empty list of strings, numbers, booleans or nulls for `in` and `contains_any`; a number for `less_than` and `greater_than`; and a string, number, boolean or null for `equals` and `not_equals`.
- **CFG-4** A field path is one or more keys joined by dots, and a key is any non-empty text without a dot. A path does not index into arrays.
- **CFG-5** Mapping keys are strings. A key that YAML reads as another type, such as `404:` or `true:`, is an error; write it in quotes.
- **CFG-6** Mapping values are absolute `http` or `https` URLs. A URL with user information (`user:password@`) is an error, because FlowBridge would not send it (FWD-2).
- **CFG-7** The YAML is read strictly. A repeated key is an error, and so is a non-finite number (`.nan`, `.inf`) and, in rule values, an unquoted scalar that only YAML 1.1 reads as a boolean or a number, such as `yes`, `no`, `on`, `off`, `010` or `1:30`.

## 3. HTTP interface

- **HTTP-1** `POST /webhook` takes an event (sections 4 to 8).
- **HTTP-2** `GET /health` answers 200 with `{"status": "ok", "version": "<version>"}` within 100 ms, also under the load of PERF-1.
- **HTTP-3** `GET /config` answers 200 with the configuration as FlowBridge understood it: validated, with defaults filled in, and with any query in the destination URLs masked.
- **HTTP-4** `GET /stats` answers 200 with the counters of section 9.
- **HTTP-5** `HEAD` is allowed wherever `GET` is. Any other path answers 404, and a known path with another method, `OPTIONS` included, answers 405 with an `Allow` header.
- **HTTP-6** FlowBridge's own responses, which means every response that is not a destination's, are JSON and carry the request ID in the `X-Request-ID` header. The results of `/webhook` and every error also carry it in the body, as `request_id`.
- **HTTP-7** FlowBridge's own errors have the body `{"error": "<code>", "message": "<text>", "request_id": "<id>"}`, with the codes of RSP-2.
- **HTTP-8** A request whose `Host` header, without its port and compared case-insensitively, is not `localhost`, `127.0.0.1`, `[::1]` or a name in `server.allowed_hosts` gets 421 `misdirected_request`. A request that carries an `Origin` header gets 403 `forbidden_origin`. Both checks apply to every path and come first. They keep web pages open in a browser on the same machine from reaching FlowBridge, directly or through DNS rebinding.

## 4. Accepting an event

- **ACC-1** A request whose `Content-Type` is `application/json` or `application/<name>+json`, in any letter case and with any parameters, is accepted. Any other `Content-Type`, an empty one or none gets 415 `unsupported_media_type`.
- **ACC-2** A `Content-Encoding` other than `identity` gets 415 `unsupported_media_type`.
- **ACC-3** A body larger than `server.max_body_bytes` gets 413 `payload_too_large`, and is not read beyond that limit.
- **ACC-4** A request whose `Via` header already holds FlowBridge's entry (FWD-2) gets 508 `loop_detected`.
- **ACC-5** A body that is not valid JSON gets 400 `invalid_request`. Valid JSON means RFC 8259 without `NaN` or `Infinity`, nested at most 64 levels deep, with no integer longer than 4,300 digits and no member name repeated within an object.
- **ACC-6** A body that is valid JSON but not an object (an array, a string, a number, a boolean or null) gets 400 `invalid_request`.
- **ACC-7** Every request gets a request ID: a new random UUID.
- **ACC-8** Events have no schema. FlowBridge reads only the fields its rules and routes name and ignores the rest.

## 5. Filtering

- **FLT-1** With `AND` the rule set passes when every rule is true, and with `OR` when at least one is.
- **FLT-2** When the rule set passes, the event goes on to routing. When it does not, `default_action` decides: `drop` drops the event and `pass` lets it through, so `pass` turns filtering off.
- **FLT-3** An empty rule list applies `default_action` directly.
- **FLT-4** A field that is missing from the event makes the rule that reads it false. This is a normal outcome, not an error.
- **FLT-5** A field whose value is null is present: null is a value like any other, so `not_equals "x"` is true for it.
- **FLT-6** A path that passes through something that is not an object, such as `a.b` when `a` is null, text or an array, finds no field (FLT-4).
- **FLT-7** A dropped event is not forwarded; the caller gets 200 with `{"result": "dropped", "request_id": "<id>"}`.

| Operator | Rule value | True when the field |
|---|---|---|
| `equals` | string, number, boolean or null | equals the value |
| `not_equals` | string, number, boolean or null | does not equal the value |
| `in` | list | equals one of the list's elements |
| `contains_any` | list | is text that contains one of the list's strings, or a list that contains one of the list's values as an element |
| `less_than` | number | is a number smaller than the value |
| `greater_than` | number | is a number greater than the value |

- **FLT-8** Values compare by their JSON type. Numbers are equal when their values are, so `2` equals `2.0`; text compares exactly and case-sensitively; booleans and null equal only themselves. Values of different types are never equal: the text `"5"` does not equal the number `5`, and `true` does not equal `1`.
- **FLT-9** `contains_any`, `less_than` and `greater_than` are false for a field of a type they do not handle, such as `less_than` on text or `contains_any` on a number.

## 6. Routing

- **RTE-1** Routes are tried in the order of the configuration, and the first one that yields a destination wins.
- **RTE-2** A route reads its field and looks its value up among the mapping keys, exactly and case-sensitively. Text is looked up as it is, and an integer by its decimal form (`404`, `-7`). Any other value (a number with a fraction or an exponent, a boolean, null, an object or an array) and a missing field yield no destination from that route.
- **RTE-3** When no route yields a destination, nothing is forwarded and the caller gets 200 with `{"result": "unrouted", "request_id": "<id>"}`. The event is logged at `warning` and counted (STA-2), so a gap in the routes shows without making the sender retry.

## 7. Forwarding

- **FWD-1** The request goes to the destination URL as a POST with the same body, byte for byte.
- **FWD-2** It carries the caller's header fields, with these exceptions:
  - the hop-by-hop fields are removed: `Connection` and every field it names, `Keep-Alive`, `Proxy-Connection`, `Proxy-Authenticate`, `Proxy-Authorization`, `TE`, `Trailer`, `Transfer-Encoding` and `Upgrade`, and also `Expect`;
  - `Host` names the destination, and `Content-Length` matches the body;
  - `Via` gets FlowBridge's entry, `1.1 flowbridge`, after any entries the caller sent;
  - `X-Request-ID` is set as FWD-3 says;
  - field names are case-insensitive, repeated fields may arrive combined into one comma-separated field (RFC 9110, section 5.3), and fields whose names contain an underscore are dropped on arrival.

  Nothing else is added: no `User-Agent`, `Accept` or `Accept-Encoding` of FlowBridge's own, and nothing taken from the environment, such as proxy settings, credential files or CA bundles. `Forwarded` and `X-Forwarded-*` fields pass unchanged, and FlowBridge does not vouch for them.
- **FWD-3** `X-Request-ID` holds the request ID. When the caller sent an `X-Request-ID` of at most 128 visible ASCII characters, it holds the caller's value, a dot and the request ID instead; a longer or otherwise unusable value is ignored.
- **FWD-4** The query string of the incoming request is not forwarded: the destination URL is used as configured.
- **FWD-5** Redirects are not followed. A redirect from the destination goes back to the caller like any other response.
- **FWD-6** `general.route_timeout` bounds the whole forward, from resolving the destination's host name to the last byte of its response. When it runs out, connecting included, the forward is abandoned and the caller gets 504 `destination_timeout` within `general.route_timeout` plus 0.5 seconds.
- **FWD-7** When the destination cannot be reached because the connection is refused, the host name does not resolve, TLS fails or the connection closes before a full response, the caller gets 502 `destination_unreachable`.
- **FWD-8** A failed forward is not retried.

## 8. Responses

- **RSP-1** The destination's response, whatever its status and content type, goes back to the caller with the same status and the same body, byte for byte and undecoded. Its header fields are kept, repeated ones included, except that the hop-by-hop fields of FWD-2 are removed, `Date` and `Server` are FlowBridge's, and `X-Request-ID` with the request ID is added when the destination sent none.
- **RSP-2** FlowBridge's own statuses and error codes:

  | Status | Code | When |
  |---|---|---|
  | 200 | | the event was dropped (FLT-7) or not routed (RTE-3) |
  | 400 | `invalid_request` | the body is not valid JSON or not an object (ACC-5, ACC-6) |
  | 403 | `forbidden_origin` | the request carries an `Origin` header (HTTP-8) |
  | 404 | `not_found` | the path is unknown (HTTP-5) |
  | 405 | `method_not_allowed` | the method is wrong (HTTP-5) |
  | 413 | `payload_too_large` | the body is too large (ACC-3) |
  | 415 | `unsupported_media_type` | the media type or content coding is not accepted (ACC-1, ACC-2) |
  | 421 | `misdirected_request` | the `Host` is not allowed (HTTP-8) |
  | 500 | `internal_error` | an unexpected error |
  | 502 | `destination_unreachable` | the destination cannot be reached (FWD-7) |
  | 504 | `destination_timeout` | the destination does not answer in time (FWD-6) |
  | 508 | `loop_detected` | the request has already passed FlowBridge (ACC-4) |

  Any other status, 503 among them, reaches the caller only from a destination.

The HTTP server answers on its own a request it cannot parse, such as a malformed request line or header fields over its limits; such answers are outside these rules.

## 9. Statistics

- **STA-1** FlowBridge counts in memory from its start, and the counts are lost when it stops. `/stats` returns them:

  ```json
  {"started_at": "2026-01-01T12:00:00Z",
   "incoming_json": 120, "incoming_rejected": 3,
   "filter_passed": 80, "filter_dropped": 40,
   "route_passed": 78, "route_dropped": 2,
   "forward_failed": 1, "internal_error": 0}
  ```

- **STA-2** `incoming_json` counts the `POST /webhook` requests whose body is a JSON object, and `incoming_rejected` those refused before filtering (HTTP-8 and ACC-1 to ACC-6). `filter_passed` and `filter_dropped` count the outcomes of filtering, and `route_passed` and `route_dropped` those of routing, a dropped route being an unrouted event. `forward_failed` counts the forwards that ended in 502 or 504, and `internal_error` the requests that ended in 500. For the requests that did not end in 500, `incoming_json` equals `filter_passed` plus `filter_dropped`, `filter_passed` equals `route_passed` plus `route_dropped`, and `forward_failed` never exceeds `route_passed`.

## 10. Logging

- **LOG-1** Every log entry is one JSON object on one line, written unbuffered to stdout. FlowBridge writes no log files: rotating and keeping its output is the job of the container runtime (DEP-4).
- **LOG-2** Every entry has `timestamp` (ISO 8601, UTC), `level`, `event` and `message`. Entries about a request add `request_id`, and `caller_request_id` when the caller sent a usable `X-Request-ID` (FWD-3). Entries about an error add `category`: `CONFIG_ERROR`, `PAYLOAD_ERROR`, `NETWORK_ERROR` or `INTERNAL_ERROR`.
- **LOG-3** Entries below `server.log_level` are not written.
- **LOG-4** What is logged, with the `event` value in brackets:
  - at start, at `info` (`start`): the version, the numbers of rules and routes, the threads and the port; and at `warning` (`all_dropped`) when the rule list is empty and `default_action` is `drop`, since then every event is dropped;
  - an invalid configuration, at `error` with `CONFIG_ERROR` (`config_error`), before the exit of RUN-5;
  - a configuration that `--validate-only` found valid, at `info` (`config_valid`);
  - every `POST /webhook` request, exactly once, at `info` (`request`), with `outcome` (`forwarded`, `dropped`, `unrouted`, `rejected`, `failed` or `error`), `status` (the status the caller gets) and `duration_ms`; when a route was found, also `route` (its index), `key` (the mapping key) and `destination_host`; for a rejected, failed or erroneous request, also `category` and `error_class`, which is the error code of RSP-2 for a rejected request and otherwise the class of the underlying error, such as `ConnectionRefusedError`;
  - a rejected request, also at `warning` with `PAYLOAD_ERROR` (`rejected`);
  - an unrouted event, also at `warning` (`unrouted`);
  - a missing field or a type mismatch during filtering and routing, at `debug` (`field`);
  - a destination timeout or failure, also at `debug` with `NETWORK_ERROR` (`network_error`), with its cause;
  - an unexpected error, at `error` with `INTERNAL_ERROR` (`internal_error`).
- **LOG-5** Event bodies, request header fields other than `X-Request-ID`, and full destination URLs are never logged. Entries name a destination by its route, mapping key and host, and carry only the field values that rules and routes read, at `debug`.
- **LOG-6** The HTTP server's own messages use the same JSON format, and it keeps no access log of its own, since LOG-4 logs every request.

## 11. Delivery

- **DLV-1** Delivery is at least once, through the sender's retries. FlowBridge does not retry (FWD-8), and a 504 can follow a forward that the destination did process, so an event that the sender retries can arrive twice. Destinations deduplicate on the sender's own event identifier, which reaches them unchanged; the request ID identifies one attempt, not an event.
- **DLV-2** FlowBridge handles requests concurrently and keeps no order between them.
- **DLV-3** A signature computed over the body and the header fields that FlowBridge forwards unchanged still verifies at the destination; a signature over the request URL does not survive the relay. `traceparent` and other tracing fields pass unchanged.

## 12. Deployment

FlowBridge has no authentication, so its deployment decides who can reach it. The repository ships a Compose example that meets these requirements, and the README explains them.

- **DEP-1** When every caller runs as a container, FlowBridge joins only the Docker networks of its callers and destinations and publishes no port. Every container on those networks can reach it.
- **DEP-2** Otherwise its port is published on the host's loopback only (`127.0.0.1:<port>:<port>`), which needs Docker Engine 28 or later. A port published on all interfaces is reachable from the network and, on Linux, bypasses ufw and firewalld.
- **DEP-3** In the container, `server.host` is `0.0.0.0`, an address of the container's own network namespace; run outside a container, FlowBridge keeps the default `127.0.0.1`.
- **DEP-4** The container's logs rotate: the example uses the `local` log driver, or `json-file` with `max-size` and `max-file`, since Docker's default `json-file` keeps everything.
- **DEP-5** The container's stop grace period is at least `general.route_timeout` plus 10 seconds, so that RUN-6 can finish.
- **DEP-6** The container runs with a read-only root filesystem, all capabilities dropped and `no-new-privileges`, and has a health check that calls `/health` with Python, since the image has no curl.

A destination that runs on the host itself, outside any container, is reached through the host's gateway address (`host-gateway`). It must listen on an address that gateway reaches, and the host's firewall must let the container through.

## 13. Performance

- **PERF-1** One container limited to 1 CPU and 256 MB, with default settings and a stand-in destination that answers at once on the same Docker network, receives 2 KB events at a steady 10 requests a second (600 a minute) for five minutes. Every response is 2xx, no request fails in transport, and the median response time is below 100 ms.
- **PERF-2** Under the same load, while the destination of a second route does not answer at all and receives one request a second, the requests of the first route keep a median response time below 100 ms.

## 14. Out of scope

FlowBridge has no user interface, no hot reload of the configuration, no authentication or encryption of its own, no database, no retries, no nested filter conditions, no rate limits and no integration with external monitoring.
