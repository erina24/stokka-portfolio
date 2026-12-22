FROM node:22.22.0-bookworm-slim

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
COPY src/ ./src/

ENV NODE_ENV=production
USER node
EXPOSE 4111
CMD ["npm", "start"]
