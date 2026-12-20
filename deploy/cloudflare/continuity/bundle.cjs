// Only bundle entry points and their module dependencies. Never upload a working directory.
const path=require("node:path");
module.exports=function bundle(web,entry="records.mjs"){
  return require(path.join(web,"node_modules/esbuild")).buildSync({
    entryPoints:[path.join(__dirname,entry)],format:"esm",platform:"browser",target:"es2022",
    nodePaths:process.env.NODE_PATH?.split(path.delimiter),bundle:true,minify:true,write:false}).outputFiles[0].text;
};
