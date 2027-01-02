# Issues

- **Read an issue**: `gh issue view <ref> --json number,title,body,state,labels,comments,url`, adding `-R <org>/<repo>` when `<ref>` is a bare number rather than a URL. Its text form adds this filter:

  ```text
  --jq '"#\(.number) \(.title)", "state: \(.state)", "labels: \([.labels[].name] | join(", "))", "url: \(.url)", "", .body, (.comments[] | "", "--- comment by \(.author.login), \(.createdAt)", "", .body)'
  ```

- **An issue's timeline**: `gh api --paginate repos/<owner>/<repo>/issues/<number>/timeline`, with `<owner>`, `<repo>`, and `<number>` from the issue's `url`. It prints one line per linked issue or pull request, with the event, URL, and title:

  ```text
  --jq '.[] | select(.event == "cross-referenced" or .event == "connected") | .event as $event | (.source.issue // .subject) | "\($event) \(.html_url // "\(.repository.html_url)/\(if .type == "pull_request" then "pull" else "issues" end)/\(.number)") \(.title)"'
  ```

  Read each linked item by its URL: an issue with **Read an issue**, a pull request as below.
- **Read a linked or found pull request**: `gh pr view <url> --json number,title,body,state,url`, in text form only:

  ```text
  --jq '"#\(.number) \(.title)", "state: \(.state)", "url: \(.url)", "", .body'
  ```

- **Search related issues**: `gh issue list -R <org>/<repo> --search '<terms>' --state all --limit 20 --json number,title,state,url`.
- **Search related pull requests**: `gh pr list -R <org>/<repo> --search '<terms>' --state all --limit 20 --json number,title,state,url`.
- **File an issue**: `gh issue create -R <org>/<repo> --title "$(<'<title file>')" --body-file <file>`. It prints the new issue's URL.
- **Comment on an issue**: `gh issue comment <url> --body-file <file>`, with the issue's URL. It prints the new comment's URL.
- **Find an issue filed with a marker**: `gh issue list -R <org>/<repo> --state all --limit 100 --json number,title,body,url --jq '[.[] | select((.body // "") | contains("<marker>"))]'`. Do not use `--search`.
- **Find a comment posted with a marker**: `gh api --paginate repos/<owner>/<repo>/issues/<number>/comments --jq '.[] | select((.body // "") | contains("<marker>")) | {body, html_url}'`, with `<owner>`, `<repo>`, and `<number>` from the issue's URL.

`<org>`/`<repo>` are `identity.org`/`identity.repo`. `<terms>` holds no `'`, so the single quotes around it hold. `<marker>` holds no `'` or `"`.
