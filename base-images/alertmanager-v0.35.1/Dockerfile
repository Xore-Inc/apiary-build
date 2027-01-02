# Derived base image: ghcr.io/xore-inc/base-alertmanager:v0.35.1.
# The same release built again from its tag with the current Go (base-golang) and a newer
# x/net, with upstream's build tag and version strings and upstream's own web interface
# files from the release (checked by hash). The two programs replace /bin/alertmanager and
# /bin/amtool; the image has no package manager. Review trigger: a new Alertmanager release.

FROM quay.io/prometheus/alertmanager:v0.35.1@sha256:03d4e362b9948eee910802ddac55f9175b320862a2de1fdef5206c3213875a09 AS upstream

FROM ghcr.io/xore-inc/base-golang:1.27-alpine@sha256:a6c280c8b8565cfc44e31460eb4ffe0c0148175389933d3489dfce949a0cc50c AS build
# The commit the tag above names (annotated tag: the ^{} line of git ls-remote --tags). Update it
# together with the version; the clone below fails when the tag has moved to another commit.
ARG ALERTMANAGER_VERSION=v0.35.1
ARG ALERTMANAGER_COMMIT=cc2a702d3833dcdb115465827b2820cdef8a0a38
ADD --checksum=sha256:c1d5fc13bcfe8acac52993ce77378f60507c04a933182feb99524f948d6b1dd4 https://github.com/prometheus/alertmanager/releases/download/v0.35.1/alertmanager-web-ui-0.35.1.tar.gz /ui.tar.gz
RUN apk add --no-cache git \
    && git clone --depth 1 --branch "${ALERTMANAGER_VERSION}" https://github.com/prometheus/alertmanager /src \
    && [ "$(git -C /src rev-parse HEAD)" = "${ALERTMANAGER_COMMIT}" ] \
    && tar -xzf /ui.tar.gz -C /src/ui/app
WORKDIR /src
RUN go get golang.org/x/net@v0.65.0 \
    && go mod tidy \
    && pkg=github.com/prometheus/common/version \
    && flags="-X $pkg.Version=${ALERTMANAGER_VERSION#v} -X $pkg.Revision=$(git rev-parse HEAD) -X $pkg.Branch=HEAD" \
    && for program in alertmanager amtool; do \
        CGO_ENABLED=0 go build -trimpath -tags netgo -ldflags="$flags" -o "/out/$program" "./cmd/$program"; \
    done \
    && /out/alertmanager --version

FROM upstream
COPY --from=build --chmod=0755 /out/alertmanager /out/amtool /bin/
RUN ["/bin/amtool", "check-config", "/etc/alertmanager/alertmanager.yml"]
# The upstream image's user, named again so that a reader and a scanner see it.
USER nobody
