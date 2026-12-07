FROM jenkins/jenkins:lts-jdk17

USER root
# Docker CLI only (the daemon is the host's, reached through /var/run/docker.sock)
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && install -m 0755 -d /etc/apt/keyrings \
 && curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc \
 && chmod a+r /etc/apt/keyrings/docker.asc \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
      > /etc/apt/sources.list.d/docker.list \
 && apt-get update && apt-get install -y --no-install-recommends docker-ce-cli \
 && rm -rf /var/lib/apt/lists/*
USER jenkins

# Creates the admin user on first start (no browser wizard needed)
COPY --chown=jenkins:jenkins init.groovy.d/ /usr/share/jenkins/ref/init.groovy.d/

# Plugins needed by the pipelines
RUN jenkins-plugin-cli --plugins \
    workflow-aggregator \
    git \
    timestamper \
    ws-cleanup \
    build-timeout \
    email-ext
