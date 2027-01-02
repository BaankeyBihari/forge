# Pull requests

- **Read a pull request**: `gh pr view <ref> --json number,title,body,author,baseRefName,headRefName,headRefOid,files,url`, adding `-R <org>/<repo>` when `<ref>` is a bare number rather than a URL. Its text form adds this filter:

  ```text
  --jq '"#\(.number) \(.title)", "author: \(.author.login)", "base: \(.baseRefName)", "head: \(.headRefName) \(.headRefOid)", "url: \(.url)", "files:", (.files[] | "  \(.path) +\(.additions) -\(.deletions)"), "", .body'
  ```

- **Its diff**: `gh pr diff <ref>`, with `-R <org>/<repo>` when `<ref>` is a bare number, sent with `>` straight to the file it is kept in.
- **Its review comments and reviews**: REST reads with `gh api --paginate --slurp` of `repos/<owner>/<repo>/pulls/<number>/comments` and `repos/<owner>/<repo>/pulls/<number>/reviews`, with `<owner>`, `<repo>`, and `<number>` from the pull request's `url`. Save each to a scratchpad file, then merge them into one JSON object `{"comments": [...], "reviews": [...]}`. `--slurp` wraps each page in a list, so flatten one level:

  ```bash
  python3 -c 'import json,sys; c,r=(sum(json.load(open(p)),[]) for p in sys.argv[1:3]); json.dump({"comments":c,"reviews":r},open(sys.argv[3],"w"),indent=1)' <comments.json> <reviews.json> <out.json>
  ```
- **The authenticated user**: `gh api user --jq .login`.
- **Find the open pull request from a branch**: `gh pr list -R <org>/<repo> --head <branch> --state open --json number,title,body,url`.
- **Create a pull request**: `gh pr create -R <org>/<repo> --base <base> --head <head> --title "$(<'<title file>')" --body-file <file>`. It prints the new pull request's URL.
- **Update a pull request**: `gh pr edit <number> -R <org>/<repo> --title "$(<'<title file>')" --body-file <file>`. It prints the pull request's URL.
- **Submit a review**: `gh api repos/<owner>/<repo>/pulls/<number>/reviews -X POST --input <file> --jq .html_url`, with `<owner>`, `<repo>`, and `<number>` from the pull request's `url`. The file holds the JSON object `{"commit_id", "event", "body", "comments"}`. It prints the review's URL (`html_url`).

`<org>`/`<repo>` are `identity.org`/`identity.repo`.
