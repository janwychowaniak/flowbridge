# FlowBridge

FlowBridge is a lightweight, configuration-driven HTTP proxy for JSON webhooks. It filters each incoming event by its content, forwards it to the destination chosen by a field of the payload, and returns the destination's response to the caller unchanged.

One YAML file holds the rules and the destinations. FlowBridge runs as one small container and keeps nothing between requests except a few counters. It has no authentication and no TLS of its own, so it belongs on a trusted machine, where [its deployment](#running-it) decides who can reach it.

## Quick start

You need Docker Engine 28 or later with Compose v2. In a clone of this repository:

```sh
cd examples
docker compose -f compose.yaml -f compose.host.yaml up --detach --wait
```

This starts FlowBridge on `http://localhost:8000` (set `FLOWBRIDGE_PORT` for another port) with [this configuration](examples/config.yaml), and a small worker in place of a real destination. The worker answers every event with what it received. So the response to this event is the worker's, as it came through FlowBridge:

```sh
curl -H 'Content-Type: application/json' -d '{"type": "task.completed", "id": 7}' http://localhost:8000/webhook
```

```json
{
  "path": "/hooks/completed",
  "fields": {
    "Host": "worker:8080",
    "User-Agent": "curl/…",
    "Accept": "*/*",
    "Content-Type": "application/json",
    "Via": "1.1 flowbridge",
    "X-Request-ID": "…",
    "Content-Length": "35"
  },
  "body": "{\"type\": \"task.completed\", \"id\": 7}"
}
```

The rules let two types of events through. FlowBridge drops any other and says so:

```sh
curl -H 'Content-Type: application/json' -d '{"type": "task.started", "id": 7}' http://localhost:8000/webhook
```

```json
{"result":"dropped","request_id":"…"}
```

To stop both containers:

```sh
docker compose -f compose.yaml -f compose.host.yaml down
```

## Configuration

```yaml
general:
  route_timeout: 5 # seconds for the whole forward, at most 10

server:
  host: 0.0.0.0 # in a container; the default is 127.0.0.1
  threads: 8 # requests handled at once
  allowed_hosts: [flowbridge] # names that callers use, besides localhost

filtering:
  default_action: drop # what happens to an event that the rules do not let through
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

- **Filtering.** With `AND` every rule has to be true, and with `OR` one is enough. An event that passes goes on to routing; for the others `default_action` is `drop` or `pass`. The operators are `equals`, `not_equals`, `in`, `contains_any`, `less_than` and `greater_than`. A rule about a field that the event does not have is false, and values of different types are never equal: the text `"5"` is not the number `5`.
- **Routing.** FlowBridge tries the routes in order and takes the first one whose mappings hold the value of its field. Mapping keys are text, so a number needs quotes: `"404": http://…`. When no route fits, the caller gets `"result": "unrouted"`, and the log has a warning.
- **Field names.** `task.queue` is the key `queue` inside the object `task`.

FlowBridge reads the file once, when it starts, and refuses to start when anything in it is wrong. In the folder of `compose.yaml`, this checks the file without starting the service:

```sh
docker compose run --rm flowbridge --validate-only
```

[The specification](docs/spec.md#2-configuration) lists every key with its default, and says exactly how the values compare.

### How many threads

`server.threads` is the number of requests that FlowBridge handles at once. A destination that does not answer keeps a thread until `route_timeout` runs out. When it has taken them all, the events for the other destinations wait, and `/health` with them.

Multiply the events a second that such a destination can get by `route_timeout`, and leave a few threads for the rest. With one event a second and a timeout of 5 seconds, that destination takes 5 threads, and the default of 8 leaves 3.

## Running it

[examples/compose.yaml](examples/compose.yaml) is a deployment to start from, and its comments give the reasons for its settings. Put your own networks and destinations in the place of the example's worker. The image is `ghcr.io/janwychowaniak/flowbridge`, for `linux/amd64`, with a tag for every version. It takes its configuration from `/etc/flowbridge/config.yaml`, and its user, UID 10001, has to be able to read the file.

- **Callers in containers.** FlowBridge joins their Docker networks and publishes no port. Every container on those networks can then reach it, at `http://flowbridge:8000/webhook`. The name has to be in `server.allowed_hosts`.
- **Callers on the host.** [examples/compose.host.yaml](examples/compose.host.yaml) publishes the port on the host's loopback only. Do not publish it on all interfaces: anyone on the network could then send events and read `/config`, and on Linux such a port bypasses ufw and firewalld.
- **Destinations on the host.** Add `extra_hosts: ["host.docker.internal:host-gateway"]` to the service, and use `host.docker.internal` in the URL. The destination has to listen on an address that this gateway reaches, not only on the loopback, and the host's firewall has to let the container through.
- **Destinations with HTTPS.** Their certificate has to come from a public certificate authority. FlowBridge brings its own list of these, and no setting adds a private one.
- **Privileges.** The example runs FlowBridge with a read-only file system, without any capabilities and as a user that is not root. It needs nothing more.
- **Health.** The example's health check asks `/health` every 30 seconds. It uses Python, since the image has no curl, and it names the port, so change it together with `server.port`.
- **The log.** FlowBridge writes JSON lines to stdout and no files, so rotation is Docker's job. The example uses the `local` driver, because the default one keeps everything. Event bodies, header fields and full destination URLs never appear in the log.
- **Stopping.** FlowBridge finishes the requests in progress first, so its grace period has to be at least `route_timeout` plus 10 seconds.

### Without GHCR

From 0.1.1 on, every [release](https://github.com/janwychowaniak/flowbridge/releases) also has the image as a file, for hosts that cannot reach the registry. With the archive and its checksum in one folder:

```sh
sha256sum --check flowbridge-0.1.1.tar.gz.sha256
docker load --input flowbridge-0.1.1.tar.gz
docker image inspect --format '{{.Id}}' ghcr.io/janwychowaniak/flowbridge:0.1.1
```

The Id has to be the one that [CHANGELOG.md](CHANGELOG.md) records for the version. It depends on Docker's image store: on `overlay2` it is the configuration digest, and on the containerd store the manifest digest of the archive. `docker info` shows `io.containerd.snapshotter.v1` for the latter.

## HTTP interface

| Request | Response |
|---|---|
| `POST /webhook` | the destination's response, or FlowBridge's own (below) |
| `GET /health` | `{"status": "ok", "version": "…"}` |
| `GET /config` | the configuration as FlowBridge understood it, with the queries of the URLs masked |
| `GET /stats` | the counters since the start |

An event is a JSON object with the `Content-Type` `application/json`, or another type that ends in `+json`. FlowBridge answers 200 with a `result` of `dropped` or `unrouted` when it did not forward the event, 502 when the destination cannot be reached, 504 when it did not answer in time, and another error status when it refuses the request. [The specification](docs/spec.md#8-responses) lists them all. Every request gets an ID, which its log entries carry. The destination gets it as `X-Request-ID`, and so does the caller, unless the destination's response already has that header.

FlowBridge does not retry, so retries are the sender's. A 504 can follow a forward that the destination did process, which means that a retried event can arrive twice, and events can overtake each other. Destinations should recognise a repeated event by the sender's own identifier.

## Development

[docs/spec.md](docs/spec.md) states the behaviour, requirement by requirement, and [CLAUDE.md](CLAUDE.md) has the commands and conventions for changing the code.

## License

MIT; see [LICENSE](LICENSE).
