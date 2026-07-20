"""sign_manifest.py — Par de claves y firma ed25519 del manifest de releases.

Cadena de confianza del updater: manifest.json lleva los sha256 de los binarios,
pero viaja por el MISMO origen que ellos, así que un origen comprometido podría
fabricar un manifest "válido". La firma ed25519 (cuya clave privada existe solo
como secret de GitHub Actions) rompe esa circularidad: el updater la verifica
con la clave pública embebida en class_assistant/updater.py.

Uso:
  uv run python packaging/sign_manifest.py keygen
      Genera un par nuevo. La clave PRIVADA (base64) se imprime UNA vez:
      guárdala como secret MANIFEST_SIGNING_KEY del repo (Settings → Secrets →
      Actions) y no la escribas en ningún archivo. La PÚBLICA (hex) se pega en
      _MANIFEST_PUBKEY_HEX de class_assistant/updater.py.

  uv run python packaging/sign_manifest.py sign <ruta\\manifest.json>
      Lee la privada de la variable de entorno CLASS_ASSISTANT_SIGNING_KEY
      (base64) y escribe manifest.json.sig (firma detached en base64) al lado.
      El workflow de release publica ese .sig como asset.
"""

import base64
import os
import sys

from nacl.signing import SigningKey


def keygen():
    sk = SigningKey.generate()
    print("Clave PRIVADA — guardar como secret MANIFEST_SIGNING_KEY; NUNCA en el repo:")
    print(" ", base64.b64encode(bytes(sk)).decode("ascii"))
    print()
    print("Clave PÚBLICA — pegar en _MANIFEST_PUBKEY_HEX de class_assistant/updater.py:")
    print(" ", bytes(sk.verify_key).hex())


def sign(manifest_path):
    seed_b64 = (os.environ.get("CLASS_ASSISTANT_SIGNING_KEY") or "").strip()
    if not seed_b64:
        sys.exit("Falta CLASS_ASSISTANT_SIGNING_KEY (clave privada en base64).")
    sk = SigningKey(base64.b64decode(seed_b64))
    with open(manifest_path, "rb") as f:
        data = f.read()
    sig_path = manifest_path + ".sig"
    with open(sig_path, "wb") as f:
        f.write(base64.b64encode(sk.sign(data).signature))
    print(f"Firmado: {sig_path}")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "keygen":
        keygen()
    elif len(sys.argv) == 3 and sys.argv[1] == "sign":
        sign(sys.argv[2])
    else:
        sys.exit(__doc__)
