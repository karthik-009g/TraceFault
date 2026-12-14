/** @type {import('next').NextConfig} */
const config = {
  output: "export",
  basePath: "/workbench",
  trailingSlash: true,
  images: { unoptimized: true },
  poweredByHeader: false,
};
export default config;
