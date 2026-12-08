import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // A static site: `npm run build` writes `out/`, which Cloudflare Pages serves as it is.
  output: "export",
  images: { unoptimized: true },
  // `next dev` would otherwise write an AGENTS.md (agent rules and upgrade nudges) into web/.
  agentRules: false,
  experimental: { agentUpgrade: false },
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
