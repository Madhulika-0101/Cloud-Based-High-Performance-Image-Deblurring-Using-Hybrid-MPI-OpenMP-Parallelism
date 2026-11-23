# ==============================================================================
# frontend/Dockerfile
# Production multi-stage container for React/Vite frontend (Nginx)
# ==============================================================================
FROM node:22-alpine AS builder

WORKDIR /app

# Copy package descriptors and install dependencies
COPY package.json package-lock.json ./
RUN npm ci

# Copy frontend source and configuration
COPY . .

# Build production static bundle to dist/
RUN npm run build

# ==============================================================================
# Production Runtime Stage (Nginx Alpine)
# ==============================================================================
FROM nginx:alpine AS runtime

# Remove default Nginx website
RUN rm -rf /usr/share/nginx/html/*

# Copy built static bundle
COPY --from=builder /app/dist /usr/share/nginx/html

# Copy custom Nginx configuration
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
