# Derived base image (#3923): ghcr.io/xore-inc/base-keycloak:26.8.4.
# The upstream image below with two changes:
# - the Red Hat package fixes. Upstream is UBI micro without a package manager, so dnf runs in
#   a UBI stage against a copy of its root filesystem, and only the packages' own files are
#   copied back over the upstream image: the user and the entrypoint are upstream's.
# - #5264: eight Java libraries that have a fixed release which no Keycloak ships yet, from
#   Maven Central by sha256, in place of the old files:
#   postgresql 42.7.14 -> 42.7.15, bcprov/bcpkix/bcutil 1.86 -> 1.87, jaxb-core/jaxb-runtime/
#   txw2 4.0.9 -> 4.0.10 (jaxb-core's own release set), saaj-impl 2.0.1 -> 3.0.6 (its API,
#   jakarta.xml.soap-api 3.0, is what Keycloak ships already).
#   Quarkus finds its libraries through three index files that name each path. A file name in
#   them is a string behind its two-byte length, so the script writes both. The build fails if
#   an old file is missing or its name is left anywhere. `kc.sh build` then assembles the server
#   from the new libraries and writes the indexes anew, as every start without --optimized does.
# Left: LatencyUtils, netty-codec-haproxy and zlib have no fix to install; opentelemetry-api
# (medium, fixed in 1.67) is one of a set that Quarkus takes at one version.
# The image is started against a real Postgres with the apiary realm import
# before a re-pin merges. Review trigger: a newer Keycloak image; a library it ships in the
# fixed release or newer goes from the list.
# See docs/CI-CD.md, "Derived base images".
FROM quay.io/keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165 AS upstream

FROM registry.access.redhat.com/ubi9/ubi:latest@sha256:35c93b76060e80aa3c44d2581b35e8d8bc1273e49af5fcb26de3ddf0c8d2c61c AS patched
COPY --from=upstream / /rootfs/
RUN dnf -y --installroot /rootfs --releasever 9 --setopt=reposdir=/etc/yum.repos.d \
        --setopt=install_weak_deps=False --setopt=tsflags=nodocs --nobest upgrade \
    && dnf --installroot /rootfs clean all \
    && rm -rf /rootfs/opt/keycloak /rootfs/var/cache/* /rootfs/var/log/* /rootfs/tmp/* \
        /rootfs/proc /rootfs/sys /rootfs/dev

FROM registry.access.redhat.com/ubi9/ubi:latest@sha256:35c93b76060e80aa3c44d2581b35e8d8bc1273e49af5fcb26de3ddf0c8d2c61c AS libraries
COPY --from=upstream /opt/keycloak /opt/keycloak
RUN python3 - <<'PY'
import hashlib, pathlib, shutil, urllib.request

ROWS = [  # group, artifact, old, new, sha256
    "org.postgresql postgresql 42.7.14 42.7.15 9776fca62dfc84f312d5c1aff9791f6f3cf56d518a8eca4a3a8dca7a95ef8881",
    "org.bouncycastle bcprov-jdk18on 1.86 1.87 12d2d3dd82a9ec15e92ec7c7943ee64f6097c6dc12c07e984f1693b77565b9aa",
    "org.bouncycastle bcpkix-jdk18on 1.86 1.87 a44be2660d72ed88673372b8cc2d53a25a5aaf27122fb803ed93f07147536aa1",
    "org.bouncycastle bcutil-jdk18on 1.86 1.87 af46dd381553fdc466cd0c18f8bf2144c7dbcb7337eee3e16cab15e96613ddf0",
    "org.glassfish.jaxb jaxb-core 4.0.9 4.0.10 fb6fa5d85cc721637b675c60985dc75ee4c589efa765083dafe85a2e2e293873",
    "org.glassfish.jaxb jaxb-runtime 4.0.9 4.0.10 69ea07f52466a10eba204489999e07444a3f2d0ead072dd3418f1a195b54e3a5",
    "org.glassfish.jaxb txw2 4.0.9 4.0.10 dec9b70428259cd9483e4ada4b6e74283adbb15cf8c218ee862563528b65982f",
    "com.sun.xml.messaging.saaj saaj-impl 2.0.1 3.0.6 70d657b7a6bf525b98cf6780ccf0c6fc27c623e7c195574258e882c4e76c48ae",
]
home = pathlib.Path("/opt/keycloak")
indexes = [home / "lib" / p for p in (
    "lib/deployment/appmodel.dat", "lib/deployment/deployment-class-path.dat", "quarkus/quarkus-application.dat")]
data = {p: p.read_bytes() for p in indexes}
text = lambda s: len(s).to_bytes(2, "big") + s.encode()
for group, name, old, new, sha in (r.split() for r in ROWS):
    url = f"https://repo1.maven.org/maven2/{group.replace('.', '/')}/{name}/{new}/{name}-{new}.jar"
    jar = urllib.request.urlopen(url, timeout=120).read()
    if hashlib.sha256(jar).hexdigest() != sha:
        raise SystemExit(f"{url}: not the recorded sha256")
    copies = [p for p in home.rglob("*.jar") if p.name in (f"{group}.{name}-{old}.jar", f"{name}-{old}.jar")]
    if not copies:
        raise SystemExit(f"{name}-{old}.jar is not in the upstream image")
    for path in copies:
        target = path.with_name(path.name.replace(old, new))
        target.write_bytes(jar)
        shutil.copystat(path, target)
        path.unlink()
    file = f"lib/main/{group}.{name}-"
    for p in indexes:
        if text(f"{file}{old}.jar") not in data[p]:
            raise SystemExit(f"{p} does not name {name}-{old}.jar")
        data[p] = data[p].replace(text(f"{file}{old}.jar"), text(f"{file}{new}.jar"))
    # the version field of the artifact, a string shortly after its name
    model = data[indexes[0]]
    at = model.index(b"t" + text(name) + b"q")
    data[indexes[0]] = model[:at] + model[at:at + 120].replace(b"t" + text(old), b"t" + text(new), 1) + model[at + 120:]
    if any(f"{name}-{old}.jar".encode() in d for d in data.values()):
        raise SystemExit(f"{name}-{old}.jar is still named in an index")
for p in indexes:
    p.write_bytes(data[p])
PY

FROM upstream
USER root
COPY --from=patched /rootfs/ /
RUN rm -rf /opt/keycloak/lib /opt/keycloak/bin
COPY --from=libraries --chown=1000:0 /opt/keycloak/lib /opt/keycloak/lib
COPY --from=libraries --chown=1000:0 /opt/keycloak/bin /opt/keycloak/bin
USER 1000
RUN ["/opt/keycloak/bin/kc.sh", "build"]
