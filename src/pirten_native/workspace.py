"""Source copy and resume guards. Never resolve a guest link against host files."""
from collections import deque
from pathlib import PurePosixPath

SKIP=set('target .mcp.json .yarnrc.yml .tool-versions .bashrc .profile .zshrc .git-credentials .authinfo .htpasswd .pgpass .terraform .kubeconfig .nuget .gradle .m2 .local .private .agents .gemini .cursor .vscode .idea .direnv .cargo .mozilla .password-store .azure .gcloud .bash_history .zsh_history .gitconfig .gitmodules .git .hg .svn .codex .claude .opencode .ssh .aws .gnupg .kube .docker .config .venv node_modules .cache __pycache__ .npmrc .netrc .pypirc .git-credentials .envrc id_rsa id_ed25519 id_ecdsa credentials.json auth.json secrets.json'.split())
PRIVATE=set('.ssh .aws .gnupg .codex .agents .mcp.json .netrc .npmrc .pypirc .git-credentials .authinfo .htpasswd .pgpass auth.toml auth.json token.json cookies.txt credentials keyring .password-store .gcloud .azure'.split())
PREFIXES=('.env','id_rsa','id_ed25519','id_ecdsa','secrets.','credentials.')
SUFFIXES=('.key','.pem','.p12','.pfx','.jks','.kdbx','.keystore','.ovpn','.ppk','.tfstate','.age','.gpg')


def protected(low):
    return low in PRIVATE or low.startswith(PREFIXES) or low.endswith(SUFFIXES)


def skip(low):
    return low in SKIP or low.endswith('.git') or protected(low)


def check_links(links):
    # All guest link targets are strings read with readlinkat. Expand chains
    # lexically, including .. after an intermediate symlink, without opening them.
    for key in links:
        current=list(key[:-1])
        remaining=deque(key[-1:])
        hops=0
        while remaining:
            part=remaining.popleft()
            if part=='..':
                if not current: raise SystemExit('拒绝启动：符号链接指向副本外')
                current.pop()
                continue
            target=links.get((*current,part))
            if target is None:
                current.append(part)
                continue
            hops+=1
            if hops>40 or target.startswith('/'):
                raise SystemExit('拒绝启动：存在绝对、循环或过深的符号链接')
            remaining.extendleft(reversed(PurePosixPath(target).parts))
