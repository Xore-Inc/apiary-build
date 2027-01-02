# Base images: where they differ from upstream

Every definition is the upstream image, pinned by digest, plus the fixes its distribution already ships (`apk`, `apt-get` or `dnf` upgrade; `pip` and `npm` upgrade themselves in the Python and Node images). Six definitions go further, because upstream ships vulnerable parts that a package upgrade does not touch. The applications themselves are kept as shipped.

| Image | What is rebuilt | Look at it again when |
|---|---|---|
| `arkime` | `geoipupdate` (v7) with the current Go; the bundled npm and the flagged node modules are updated in place. `tar` inside `node-gyp` stays as upstream, because the fix is a major release that `node-gyp` rejects. | a `node-gyp` release accepts tar 8 |
| `zeek` | Debian's `python3-git` becomes GitPython from PyPI. Zeek links against libnode, and Debian only ships nodejs 20, so Node.js 22 is compiled as a shared libnode (pinned by checksum) and the same Zeek release is built against it with the official image's flags. This row takes about an hour. | Node 22 has a security release (`NODE_VERSION`, `NODE_SHA256`), or Zeek moves to a newer libnode |
| `elasticsearch` | `parquet-hadoop-bundle`, Bouncy Castle, `json-smart` and `accessors-smart` are replaced with their fixed releases. The build fails when the release ships other versions than expected. | an Elasticsearch release ships them fixed |
| `kibana` | Node.js is replaced with a newer official build, and the version line in Kibana's `package.json` with it. The flagged node modules are replaced in place with their fixed releases (list in the Dockerfile header). `domutils` 4 gets two lines added, because `css-select` and `cheerio-select` still call seven names it no longer exports. The build runs Kibana's own users of these modules and compares the answers with upstream's. | a Kibana release ships Node.js and these modules fixed, or cheerio and cheerio-select accept domutils 4 |
| `oauth2-proxy` | The same release is built from source with the current Go and fixed `x/net` and `go-jose`, with upstream's build flags and version string. | a release comes out that is built with a fixed Go |
| `registry` | The same release is built from source with the current Go and a newer `x/net`, with upstream's build tag and version string. | a release comes out that is built with both |
| `alertmanager` | The same release is built from source with the current Go and a newer `x/net`, with upstream's build tag, version string and web interface files. | a newer release comes out |

The smoke tests in these Dockerfiles run at build time.

**A new definition:** add the folder and its row in `images.yml`, merge, and wait for the first publish. Then change `FROM upstream:tag@...` to `FROM ghcr.io/xore-inc/base-<name>:<tag>@...` in the repositories that use it. The re-pin only moves digests of images that are already pinned under this name.
