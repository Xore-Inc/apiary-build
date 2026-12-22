# The smallest image that proves the shared workflow end to end.
FROM ghcr.io/xore-inc/base-alpine:3.25@sha256:83acee8b1bd9a26708d36049f5e762f10b5a9b83dcd8292453dd30a5ca151e74
ARG GIT_SHA=unknown
RUN echo "$GIT_SHA" >/revision
USER 65534
CMD ["cat", "/revision"]
