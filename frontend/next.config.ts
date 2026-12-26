import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  logging: { incomingRequests: { ignore: [
    /^\/api\/proxy\/auth\/google\/callback(?:\?|$)/,
    /^\/(?:api\/)?admin(?:\/|\?|$)/i,
    /^\/(?:join|verify-otp|api\/proxy\/auth)(?:\/|\?|$)/i,
  ] } },
  webpack: (config) => {
    config.resolve.alias.canvas = false;
    return config;
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'" },
        ],
      },
      {
        source: "/api/proxy/chat/stream",
        headers: [
          { key: "X-Accel-Buffering", value: "no" },
          { key: "Cache-Control", value: "private, no-store, no-transform" },
        ],
      },
    ];
  },
};

export default nextConfig;
