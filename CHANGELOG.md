# Changelog

The notes of a version are the message of its tag and the text of its release on GitHub. Here they stand beside the digests that the version was published under. A tag is never pushed again, so a correction to its notes comes here, as an erratum.

## 0.1.1 — 2026-12-23

`ghcr.io/janwychowaniak/flowbridge@sha256:d9a10c6c31e5c9436aace3bbbc1c224a1cdb328deb340bda246ce5df7dc9bf1c`

Configuration digest `sha256:27262ac6793c223c76069e0c2d0761d382d257e4be7a24cf79ebffd9b7731334`, which is the image's Id on Docker's `overlay2` image store, after a pull and after loading the archive alike. On the containerd image store the Id is the digest above after a pull. After loading the archive it is `sha256:c50874ab59a9fb0fa645cc4dcbe70838179d8b17014fb99d964ab2705a3cccc1`, the archive's own manifest. Python 3.12.16.

Every release now comes with files for hosts that cannot reach GHCR. The service itself works as in 0.1.0.

- The release on GitHub carries the image as an archive, with its SHA-256 checksum.
- This changelog records the digests of every version, and the README says how to load an archive and compare the image with them.

## 0.1.0 — 2026-12-22

`ghcr.io/janwychowaniak/flowbridge@sha256:dba4fc31436542e71d3d0d6629f8cb6b5e9a9eba84bbc24e7be0c7e3fa51de36`

Configuration digest `sha256:8dfad8f0e19c9dec188da5f2d3d092f2bbeb7cdfbc293292e9315a879a0c2025`, which is the image's Id on Docker's `overlay2` image store. On the containerd image store the Id is the digest above. Python 3.12.16.

The first release: an HTTP proxy for JSON webhooks. It filters each event by its content, forwards it to the destination that a field of the event selects, and returns the destination's response to the caller unchanged.

- One YAML file holds the rules and the destinations. It is read strictly, once, at the start.
- The body reaches the destination byte for byte, and the header fields pass, apart from those about the connection. The whole forward has one deadline, and nothing is retried.
- `/health`, `/config` and `/stats` show the state of the service, and the log is JSON on stdout.
- The image runs as UID 10001 and needs neither a writable file system nor capabilities. The Compose example publishes no port, or one on the host's loopback only.

Erratum: the message of the tag has only the name and the version. This version has no release on GitHub and no archive.
