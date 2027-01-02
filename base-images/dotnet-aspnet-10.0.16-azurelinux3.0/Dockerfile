# Derived base image (#3923): ghcr.io/xore-inc/base-dotnet-aspnet:10.0.16-azurelinux3.0.
# Azure Linux fixes applied at build time (tdnf upgrade): the pinned digest lags the distribution.
# See docs/CI-CD.md, "Derived base images".
FROM mcr.microsoft.com/dotnet/aspnet:10.0.16-azurelinux3.0@sha256:ad931f324f032d0f7b380a8a65ebb096069daf96e36d31f19d88714aca697550

RUN tdnf -y upgrade && tdnf clean all
