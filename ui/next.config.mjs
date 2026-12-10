/** Static export: the FastAPI server (or any static host such as Vercel) serves ui/out. */
const config = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
};
export default config;
