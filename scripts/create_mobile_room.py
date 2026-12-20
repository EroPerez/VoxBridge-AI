"""Create private call or listener invitations using the signaling host admin token."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import urllib.parse
import urllib.request

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server",required=True)
    parser.add_argument("--admin-token-file",required=True)
    parser.add_argument("--output-dir",required=True)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--meeting-mic",action="store_true",help="Authorize translated speech to the host meeting microphone")
    modes.add_argument("--listener",action="store_true",help="Create one personal listening pass instead of a call")
    args=parser.parse_args()
    parsed=urllib.parse.urlparse(args.server)
    if parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ("","/") or parsed.query or parsed.fragment:
        parser.error("Provide the server origin only")
    if parsed.scheme=="http":
        try:local=ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:local=False
        if not local:parser.error("HTTPS required outside loopback")
    token_path=Path(args.admin_token_file)
    stat=token_path.lstat()
    if token_path.is_symlink() or not token_path.is_file() or stat.st_size>1024 or (os.name!="nt" and (stat.st_uid!=os.getuid() or stat.st_mode&0o077)):
        parser.error("Admin token file must be private")
    token=token_path.read_text(encoding="utf-8").strip()
    origin=args.server.rstrip("/")
    # Refuse redirects, which could send authorization to an unintended endpoint.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*_):return None
    endpoint="/meeting-mics" if args.meeting_mic else "/listeners" if args.listener else "/rooms"
    request=urllib.request.Request(origin+endpoint,method="POST",headers={"Authorization":"Bearer "+token})
    with urllib.request.build_opener(NoRedirect()).open(request,timeout=10) as response:
        if response.status!=201:raise RuntimeError("Room creation failed")
        result=json.loads(response.read(16384))
    target=Path(args.output_dir)
    target.mkdir(mode=0o700,parents=False,exist_ok=False)
    created=[]
    try:
        for role in (("mic",) if args.meeting_mic else ("listener",) if args.listener else ("caller","callee")):
            path=target/(role+".txt" if args.listener or args.meeting_mic else role+".json")
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            created.append(path)
            with os.fdopen(fd,"w",encoding="utf-8") as file:
                if args.listener or args.meeting_mic:
                    file.write(result["room"]+"."+result["credentials"][role]+"\n")
                    continue
                json.dump({"server":origin,"room":result["room"],"role":role,"token":result["credentials"][role],"expires_in":result["expires_in"]},file,indent=2)
        print("Private invitation files created in",target)
        print("Share each file only with its intended participant; do not commit them.")
    except BaseException:
        for path in created:path.unlink(missing_ok=True)
        target.rmdir()
        raise
if __name__=="__main__":main()
