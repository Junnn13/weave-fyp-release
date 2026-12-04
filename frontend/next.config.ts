import type { NextConfig } from "next";
import { MAX_DOCUMENT_REQUEST_BYTES } from "./lib/document-limits";

const nextConfig: NextConfig = {
  distDir: process.env.WEAVE_DIST_DIR || ".next",
  agentRules: false,
  poweredByHeader: false,
  experimental: {
    useTypeScriptCli: false,
    // Keep one extra byte so streamed oversized bodies trigger our explicit 413.
    proxyClientMaxBodySize: MAX_DOCUMENT_REQUEST_BYTES + 1,
  },
};

export default nextConfig;
