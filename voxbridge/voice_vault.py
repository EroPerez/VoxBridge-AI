"""Authenticated encryption of authorized voice references; no automatic recording."""
import argparse
from contextlib import contextmanager
import getpass
import os
from pathlib import Path
import secrets
import sys
import tempfile
from .providers import decode_audio,wav_bytes

MAGIC=b"VBVOICE1"
MAX_WAV=16000*2*30+64
SERVICE="VoxBridge voice vault"

def derive(passphrase,salt):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    if not isinstance(passphrase,str) or not 12<=len(passphrase)<=256:
        raise ValueError("Passphrase must contain 12–256 characters")
    return Scrypt(salt=salt,length=32,n=2**17,r=8,p=1).derive(passphrase.encode("utf-8"))

def seal(audio,passphrase):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not 96044<=len(audio)<=MAX_WAV or not audio.startswith(b"RIFF"):
        raise ValueError("Expected 3–30 seconds of mono PCM WAV")
    salt=secrets.token_bytes(16);nonce=secrets.token_bytes(12)
    header=MAGIC+salt+nonce
    return header+AESGCM(derive(passphrase,salt)).encrypt(nonce,audio,header)

def unseal(data,passphrase):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    if not len(MAGIC)+28+16<len(data)<=MAX_WAV+64 or not data.startswith(MAGIC):
        raise ValueError("Invalid voice vault")
    salt=data[8:24];nonce=data[24:36];header=data[:36]
    try:
        audio=AESGCM(derive(passphrase,salt)).decrypt(nonce,data[36:],header)
    except InvalidTag:raise ValueError("Voice vault authentication failed") from None
    if not 96044<=len(audio)<=MAX_WAV or not audio.startswith(b"RIFF"):
        raise ValueError("Invalid decrypted reference")
    return audio

def private_write(path,data):
    path=Path(path)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise

def trusted_keyring():
    try:
        import keyring
    except ImportError:
        raise ValueError("Instala keyring para guardar claves en el almacén del sistema.") from None
    backend=keyring.get_keyring()
    # Explicit native vaults only; reject plaintext/alternate backends and generic chaining.
    name=type(backend).__module__
    if not name.startswith(("keyring.backends.Windows","keyring.backends.macOS","keyring.backends.SecretService","keyring.backends.kwallet")):
        raise ValueError("No supported native credential vault configured")
    return keyring

def keyring_secret(profile):
    if not isinstance(profile,str) or not 1<=len(profile)<=128 or not all(c.isalnum() or c in "_-" for c in profile):
        raise ValueError("Invalid voice profile identifier")
    secret=trusted_keyring().get_password(SERVICE,profile)
    if not secret:raise ValueError("Voice profile is locked; enroll with native keyring first")
    return secret

@contextmanager
def decrypted_reference(path,passphrase,allow_temporary=False):
    source=Path(path)
    if not source.is_file() or source.stat().st_size>MAX_WAV+64:
        raise ValueError("Invalid encrypted reference file")
    data=unseal(source.read_bytes(),passphrase)
    if sys.platform.startswith("linux") and hasattr(os,"memfd_create"):
        fd=os.memfd_create("voxbridge-voice",flags=os.MFD_CLOEXEC)
        try:
            with os.fdopen(os.dup(fd),"wb") as f:f.write(data)
            os.lseek(fd,0,os.SEEK_SET)
            yield "/proc/self/fd/"+str(fd)
        finally:os.close(fd)
    elif allow_temporary:
        with tempfile.TemporaryDirectory(prefix="voxbridge-voice-") as directory:
            output=Path(directory)/"reference.wav"
            private_write(output,data)
            yield str(output)
    else:
        raise ValueError("Encrypted voice reference needs Linux memfd, or explicit opt-in to a temporary plaintext WAV")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    enroll=sub.add_parser("enroll")
    enroll.add_argument("--input",required=True)
    enroll.add_argument("--output",required=True)
    enroll.add_argument("--confirm-authorized-voice",action="store_true")
    enroll.add_argument("--keyring-profile",help="Save generated key in the native OS credential vault")
    delete=sub.add_parser("delete")
    delete.add_argument("--vault",required=True)
    delete.add_argument("--keyring-profile")
    delete.add_argument("--confirm-delete",action="store_true")
    args=parser.parse_args()
    try:
        if args.action=="delete":
            if not args.confirm_delete:raise ValueError("Explicit delete confirmation required")
            path=Path(args.vault)
            if path.is_symlink() or not path.is_file():raise ValueError("Invalid vault")
            with path.open("rb") as f:
                if f.read(len(MAGIC))!=MAGIC:raise ValueError("Not a VoxBridge voice vault")
            if args.keyring_profile:
                ring=trusted_keyring()
                secret=ring.get_password(SERVICE,args.keyring_profile)
                if secret:
                    if path.stat().st_size>MAX_WAV+64:raise ValueError("Invalid vault")
                    unseal(path.read_bytes(),secret)
                    ring.delete_password(SERVICE,args.keyring_profile)
            path.unlink()
            print("Encrypted voice profile deleted; any original recording or backups remain user-managed.")
            return 0
        if not args.confirm_authorized_voice:raise ValueError("Own or explicitly authorized voice required")
        p=Path(args.input)
        if not p.is_file() or p.stat().st_size>64*1024*1024:raise ValueError("Invalid reference input")
        pcm=decode_audio(p.read_bytes())
        if not 16000*2*3<=len(pcm)<=16000*2*30:raise ValueError("Reference must contain 3–30 seconds of audio")
        if args.keyring_profile:
            profile=args.keyring_profile
            if not 1<=len(profile)<=128 or not all(c.isalnum() or c in "_-" for c in profile):raise ValueError("Invalid profile identifier")
            ring=trusted_keyring()
            if ring.get_password(SERVICE,profile):raise ValueError("Profile identifier already exists")
            password=secrets.token_urlsafe(32)
        else:
            password=getpass.getpass("Voice vault passphrase: ")
            if password!=getpass.getpass("Repeat passphrase: "):raise ValueError("Passphrases do not match")
        private_write(args.output,seal(wav_bytes(pcm),password))
        if args.keyring_profile:
            try:ring.set_password(SERVICE,profile,password)
            except Exception:
                Path(args.output).unlink(missing_ok=True)
                raise
        print("Encrypted voice profile enrolled locally.")
        return 0
    except Exception as exc:
        print("Voice vault:",str(exc) if isinstance(exc,(ValueError,OSError)) else type(exc).__name__,file=sys.stderr)
        return 1
if __name__=="__main__":sys.exit(main())
