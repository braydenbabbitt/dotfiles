#!/usr/bin/env node
// Helpers for marking GitHub PR files as "Viewed" for the authenticated gh user.
//
//   pr-viewed.mjs list <pr>                 every changed file as TSV: viewedState  status  path  previousPath
//   pr-viewed.mjs import-only <pr> [file]   unviewed files whose diff touches only import statements
//   pr-viewed.mjs mark <pr> <file|->        mark each path (one per line) as viewed
//   pr-viewed.mjs summary <pr>              counts of VIEWED / UNVIEWED / DISMISSED
//
// <pr> is a PR URL (any github.com/<o>/<r>/pull/<n>/... form) or a bare number for the current repo.

import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

const gh = (args, input) =>
  execFileSync("gh", args, { encoding: "utf8", maxBuffer: 1 << 28, input, stdio: ["pipe", "pipe", "pipe"] });

const parsePr = (ref) => {
  const m = /github\.com\/([^/]+)\/([^/]+)\/pull\/(\d+)/.exec(ref ?? "");
  if (m) return { owner: m[1], repo: m[2], number: Number(m[3]) };
  if (/^\d+$/.test(ref ?? "")) {
    const [owner, repo] = gh(["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]).trim().split("/");
    return { owner, repo, number: Number(ref) };
  }
  throw new Error(`Not a PR URL or number: ${ref}`);
};

const graphqlFiles = ({ owner, repo, number }) => {
  const query = `query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){pullRequest(number:$n){
    id baseRefOid headRefOid
    files(first:100,after:$c){pageInfo{hasNextPage endCursor} nodes{path viewerViewedState}}}}}`;
  const fetchPage = (cursor, acc) => {
    const args = ["api", "graphql", "-f", `query=${query}`, "-f", `o=${owner}`, "-f", `r=${repo}`, "-F", `n=${number}`];
    if (cursor) args.push("-f", `c=${cursor}`);
    const pr = JSON.parse(gh(args)).data.repository.pullRequest;
    const next = { ...pr, nodes: [...acc.nodes, ...pr.files.nodes] };
    return pr.files.pageInfo.hasNextPage ? fetchPage(pr.files.pageInfo.endCursor, next) : next;
  };
  return fetchPage(null, { nodes: [] });
};

const restFiles = ({ owner, repo, number }) =>
  gh(["api", "--paginate", `repos/${owner}/${repo}/pulls/${number}/files?per_page=100`, "--jq", ".[] | @json"])
    .split("\n")
    .filter(Boolean)
    .map((line) => JSON.parse(line));

const fileAt = ({ owner, repo }, sha, path) => {
  try {
    return gh(["api", "-H", "Accept: application/vnd.github.raw", `repos/${owner}/${repo}/contents/${encodeURI(path)}?ref=${sha}`]);
  } catch {
    return null;
  }
};

const importLineNumbers = (text) =>
  text.split("\n").reduce(
    (acc, line, i) => {
      const inside = acc.open || /^import\b/.test(line);
      if (!inside) return acc;
      acc.lines.add(i + 1);
      const closes = /from\s+["'][^"']+["'];?\s*$/.test(line) || /^import\s+["'][^"']+["'];?\s*$/.test(line);
      return { lines: acc.lines, open: !closes };
    },
    { lines: new Set(), open: false },
  ).lines;

const changedLines = (patch) =>
  [...patch.matchAll(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/gm)].reduce(
    (acc, m) => {
      const range = (start, count) => Array.from({ length: count }, (_, k) => start + k);
      const oldStart = Number(m[1]);
      const newStart = Number(m[3]);
      acc.old.push(...range(oldStart, m[2] === undefined ? 1 : Number(m[2])));
      acc.new.push(...range(newStart, m[4] === undefined ? 1 : Number(m[4])));
      return acc;
    },
    { old: [], new: [] },
  );

const zeroContextPatch = (patch) => {
  // The REST patch carries 3 lines of context; recompute hunks with only +/- lines.
  const hunks = [];
  let oldNo = 0;
  let newNo = 0;
  patch.split("\n").forEach((line) => {
    const header = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    if (header) {
      oldNo = Number(header[1]);
      newNo = Number(header[2]);
      return;
    }
    if (line.startsWith("-")) hunks.push(`@@ -${oldNo++},1 +${newNo},0 @@`);
    else if (line.startsWith("+")) hunks.push(`@@ -${oldNo},0 +${newNo++},1 @@`);
    else if (!line.startsWith("\\")) {
      oldNo++;
      newNo++;
    }
  });
  return hunks.join("\n");
};

const isImportOnly = (pr, file, baseSha, headSha) => {
  if (file.status !== "modified" && file.status !== "renamed") return false;
  if (!/\.(c|m)?[jt]sx?$/.test(file.filename) || !file.patch) return false;
  const oldText = fileAt(pr, baseSha, file.previous_filename ?? file.filename);
  const newText = fileAt(pr, headSha, file.filename);
  if (oldText === null || newText === null) return false;
  const { old: oldChanged, new: newChanged } = changedLines(zeroContextPatch(file.patch));
  if (oldChanged.length + newChanged.length === 0) return false;
  const ok = (text, numbers) => {
    const imports = importLineNumbers(text);
    const lines = text.split("\n");
    return numbers.every((n) => imports.has(n) || (lines[n - 1] ?? "").trim() === "");
  };
  return ok(oldText, oldChanged) && ok(newText, newChanged);
};

const readPaths = (source) =>
  readFileSync(source === "-" ? 0 : source, "utf8")
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

const [command, ref, listArg] = process.argv.slice(2);
const pr = parsePr(ref);

if (command === "list") {
  const viewed = new Map(graphqlFiles(pr).nodes.map((n) => [n.path, n.viewerViewedState]));
  restFiles(pr).forEach((f) =>
    console.log([viewed.get(f.filename) ?? "?", f.status, f.filename, f.previous_filename ?? ""].join("\t")),
  );
} else if (command === "import-only") {
  const { baseRefOid, headRefOid, nodes } = graphqlFiles(pr);
  const unviewed = new Set(nodes.filter((n) => n.viewerViewedState !== "VIEWED").map((n) => n.path));
  const scope = listArg ? new Set(readPaths(listArg)) : unviewed;
  restFiles(pr)
    .filter((f) => unviewed.has(f.filename) && scope.has(f.filename))
    .filter((f) => isImportOnly(pr, f, baseRefOid, headRefOid))
    .forEach((f) => console.log(f.filename));
} else if (command === "mark") {
  const { id } = graphqlFiles(pr);
  const mutation = "mutation($id:ID!,$p:String!){markFileAsViewed(input:{pullRequestId:$id,path:$p}){clientMutationId}}";
  const failures = readPaths(listArg).filter((path) => {
    try {
      gh(["api", "graphql", "-f", `query=${mutation}`, "-f", `id=${id}`, "-f", `p=${path}`]);
      return false;
    } catch (e) {
      console.error(`FAIL ${path}: ${e.stderr ?? e.message}`);
      return true;
    }
  });
  console.log(`failures: ${failures.length}`);
} else if (command === "summary") {
  const counts = graphqlFiles(pr).nodes.reduce((acc, n) => ({ ...acc, [n.viewerViewedState]: (acc[n.viewerViewedState] ?? 0) + 1 }), {});
  console.log(Object.entries(counts).map(([k, v]) => `${v} ${k}`).join("\n"));
} else {
  console.error("usage: pr-viewed.mjs <list|import-only|mark|summary> <pr> [paths-file|-]");
  process.exit(1);
}
