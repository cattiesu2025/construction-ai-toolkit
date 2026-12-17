# App service (NestJS). Build context: repository root (the seed reads data/ and config/).
FROM node:22-slim
RUN apt-get update && apt-get install -y --no-install-recommends openssl && rm -rf /var/lib/apt/lists/*
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
COPY web/api/package.json ./api/
COPY web/client/package.json ./client/
RUN npm ci --workspace api
COPY web/api ./api
RUN npm run prisma:generate --workspace api && npm run build --workspace api
COPY data /app/data
COPY config /app/config
WORKDIR /app/web/api
EXPOSE 3001
# Apply migrations, load the sample data into an empty database, then serve.
CMD ["sh", "-c", "npx prisma migrate deploy && npx prisma db seed && exec node dist/main.js"]
