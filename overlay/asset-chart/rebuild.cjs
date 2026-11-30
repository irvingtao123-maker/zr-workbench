// From this directory: npm ci && npm run rebuild
const path = require("node:path");
const webpack = require("webpack");
webpack({
  context: __dirname,
  mode: "production",
  entry: path.join(__dirname, "entry.mjs"),
  target: ["web", "es2022"],
  experiments: { outputModule: true },
  output: { path: __dirname, filename: "sankey.mjs", library: { type: "module" } },
  performance: { hints: false },
}, (error, stats) => {
  if (error || stats.hasErrors()) {
    console.error(error || stats.toString({ all: false, errors: true }));
    process.exitCode = 1;
  }
});
