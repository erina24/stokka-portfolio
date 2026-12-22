FROM node:22.16.0-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/*

RUN npm install --global firebase-tools@15.37.0

WORKDIR /workspace
COPY firebase.json ./firebase.json

EXPOSE 9099 4000

CMD ["firebase", "emulators:start", "--only", "auth", "--project", "demo-rolling-stock", "--import=/opt/firebase/data", "--export-on-exit=/opt/firebase/data", "--non-interactive"]
