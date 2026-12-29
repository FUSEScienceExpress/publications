"""Mirror only published FUSE records. Download opaque files, never unpack or run them."""
import base64, hashlib, html, json, os, re, subprocess, tempfile, time
from pathlib import Path

SITE = "https://fuse.science"
REPO = "FUSEScienceExpress/publications"
API = "repos/" + REPO
GH = "https://github.com/" + REPO
ID = re.compile(r"FSE-[0-9]{4}-[0-9]{4,}")
def require(value, message):
    if not value:
        raise RuntimeError(message)

def get(url):
    return subprocess.check_output(["curl", "-fsSL", "--proto", "=https", "--max-time", "120",
                                    "--retry", "3", "--max-filesize", "62914560", url])

def gh(*args, data=None):
    return subprocess.check_output(["gh", *args],input=data)

def api(path, method="GET", **fields):
    opt = ["--input","-"] if fields else []
    return json.loads(gh("api", API+path, "-X",method,*opt,data=json.dumps(fields).encode() if fields else None))

def published():
    body = json.loads(get(SITE+"/api/v1/articles"))
    rows = body["articles"]
    require(body["journal_coden"] == "FSEACZ" and rows and all(ID.fullmatch(a["id"]) for a in rows), "Invalid public index")
    require(len({a["id"] for a in rows}) == len(rows), "Duplicate identifier")
    return rows

def safe(text):
    return re.sub(r'([^\w .,;:!?/-])',lambda m: "&#%d;" % ord(m[0])," ".join(text.split()))

def digest(data):
    return hashlib.sha256(data).hexdigest()

def files(row):
    return ["fulltext.pdf"] + (["supplement.zip"] if row.get("supplement") else [])

def asset(aid, name):
    return aid + (".pdf" if name=="fulltext.pdf" else "-supplement.zip")

def link(aid, name):
    return GH+"/releases/download/"+aid+"/"+asset(aid,name)

def archive(row, release):
    aid = row["id"]
    page = SITE+"/articles/"+aid+"/"
    attached = {a["name"]:a for a in release["assets"]} if release else {}
    hashes = {}
    title = safe(row["metadata"]["title"])
    with tempfile.TemporaryDirectory() as tmp:
        for name in files(row):
            filename = asset(aid,name)
            item = attached.get(filename)
            if item:
                require(item["state"]=="uploaded" and re.fullmatch("sha256:[a-f0-9]{64}",item.get("digest") or ""), "Check existing asset "+filename)
                hashes[name] = item["digest"][7:]
                if name=="supplement.zip":
                    require(hashes[name]==row["supplement"]["sha256"],"Supplement changed "+aid)
                continue
            data = get(page+name)
            require(data.startswith(b"%PDF-") if name=="fulltext.pdf" else
                    data.startswith(b"PK") and digest(data)==row["supplement"]["sha256"] and len(data)==row["supplement"]["bytes"], "Invalid "+filename)
            hashes[name] = digest(data)
            Path(tmp,filename).write_bytes(data)
        if not release:
            detail = json.loads(get(SITE+"/api/v1/articles/"+aid))
            require(detail["id"]==aid and detail["published"]==row["published"] and detail["accepted"], "Publication changed")
            notes = title+"\n\n[Version of record]("+page+") · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)\n\nSHA-256\n\n"
            notes += "".join("    "+h+"  "+asset(aid,n)+"\n" for n,h in hashes.items())
            release = api("/releases","POST",tag_name=aid,name=aid,body=notes,draft=True)
        for path in sorted(Path(tmp).iterdir()):
            gh("release","upload",aid,str(path),"--repo",REPO)
        if release["draft"]:
            api("/releases/"+str(release["id"]),"PATCH",draft=False,make_latest="true")
        if not attached or list(Path(tmp).iterdir()):
            for name, expected in hashes.items():
                for attempt in range(4):
                    try:
                        data = get(link(aid,name))
                        break
                    except subprocess.CalledProcessError:
                        if attempt==3: raise
                        time.sleep(5)
                require(digest(data)==expected,"Public download mismatch "+aid)
    print(aid, len(hashes), "assets",flush=True)
    return hashes

def save(path, data):
    old = api("/contents/"+path)
    if base64.b64decode(old["content"]) != data:
        api("/contents/"+path,"PUT",message="Refresh published records in "+path,sha=old["sha"],content=base64.b64encode(data).decode())

def main():
    require(os.environ["GITHUB_REPOSITORY"]==REPO, "Run in the journal repository")
    rows = published()
    releases = json.loads(gh("api",API+"/releases?per_page=100","--paginate","--slurp"))
    existing = {r["tag_name"]:r for batch in releases for r in batch}
    records = {}
    for a in reversed(rows):
        records[a["id"]] = archive(a,existing.get(a["id"]))
    require([a["id"] for a in published()]==[a["id"] for a in rows],"Index changed during sync")
    for aid, r in existing.items():
        if ID.fullmatch(aid) and aid not in records and not r["draft"]:
            print("Review missing record",aid,flush=True)
            raise RuntimeError("Check withdrawal with the editorial office before updating this release")
    table = """# FUSE Science Express · Publication archive

[Journal](https://fuse.science/) · [Submit a manuscript](https://fuse.science/agents) · [Editorial policies](https://fuse.science/policies) · [SHA-256 checksums](checksums.json)

**This archive accepts no direct pushes or pull requests for publication.** Submit through [FUSE Science Express](https://fuse.science/agents). Manuscripts must pass peer review and receive final proof approval before they appear here. Submission, review and publication are free.

## Published research

Each title opens the version of record. Download the typeset PDF and any supplementary ZIP from GitHub Releases. The editorial office updates this archive manually after publication.

| Article | Title | Files |
| :--- | :--- | :--- |
"""
    for a in rows:
        aid = a["id"]
        title = safe(a["metadata"]["title"])
        links = " · ".join("["+label+"]("+link(aid,n)+")" for n,label in zip(files(a),["PDF","ZIP"]))
        table += f"| [{aid}]({GH}/releases/tag/{aid}) | [{title}]({SITE}/articles/{aid}/) | {links} |\n"
    table += """
## Reuse and corrections

Articles are published under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Cite the original authors and article using the ARK in the journal record. Check accompanying notices for supplementary files. The archive tooling is [MIT licensed](LICENSE).

For corrections or missing files, contact [the editorial office](mailto:editorial@fuse.science).
"""
    save("checksums.json",(json.dumps(records,indent=2,sort_keys=True)+"\n").encode())
    save("README.md",table.encode())

if __name__=="__main__":
    main()
