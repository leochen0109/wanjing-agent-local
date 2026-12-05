/** Static export: `npm run build` writes out/, then scripts/publish.mjs copies it to ../web, which FastAPI serves.
 *  No Node.js is needed at runtime. */
const nextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
};
export default nextConfig;
