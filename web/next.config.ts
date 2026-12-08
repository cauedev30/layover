import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // A static site: `npm run build` writes `out/`, which Cloudflare Pages serves as it is.
  output: "export",
  images: { unoptimized: true },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
