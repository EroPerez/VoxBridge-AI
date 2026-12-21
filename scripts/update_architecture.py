"""Generate the runtime reference without loading models, drivers or credentials."""
import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs/runtime-reference.md"


def source(module):
    path = ROOT / "voxbridge" / (module + ".py")
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def constant(tree, name):
    """Read literal settings and simple products such as 20 * 60."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            value = node.value
            if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mult):
                return ast.literal_eval(value.left) * ast.literal_eval(value.right)
            return ast.literal_eval(value)
    raise ValueError(f"Missing setting {name}. Update the architecture extractor.")


def mobile_routes(tree):
    routes = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        if call.func.attr != "add_routes":
            continue
        for route in call.args[0].elts:
            method = route.func.attr.upper()
            path = ast.literal_eval(route.args[0])
            routes.append((method, path, ast.unparse(route.args[1])))
    if not routes:
        raise ValueError("No mobile routes found. Check the aiohttp registration.")
    return sorted(routes, key=lambda row: (row[1], row[0]))


def render():
    studio, signaling, pipeline, live, hex_api = map(
        source, ("studio", "signaling", "pipeline", "live", "hex_api")
    )
    lines = [
        "# Referencia de ejecución",
        "",
        "Generada con `python3 scripts/update_architecture.py`. Edita el código o el generador y vuelve a ejecutarlo.",
        "",
        "[Arquitectura](architecture.md) · [Señalización](mobile-signaling.md) · [Vinculación](mobile-pairing.md)",
        "",
        "## Adaptadores predeterminados de Studio",
        "",
        "Valores de [BACKENDS](../voxbridge/studio.py). Las opciones adicionales como JACK se describen en [audio](audio-backends.md).",
        "",
        "| Plataforma de Python | Adaptador |",
        "|---|---|",
    ]
    for platform, backend in sorted(constant(studio, "BACKENDS").items()):
        lines.append(f"| `{platform}` | `{backend}` |")
    lines += ["", "## Parámetros de procesamiento y señalización", "",
              "| Parámetro | Valor | Unidad |", "|---|---:|---|"]
    for module, tree, settings in [
        ("pipeline", pipeline, [("FRAME", "bytes por trama"), ("MAX_SEGMENT_FRAMES", "tramas por segmento"),
                                ("SILENCE_FRAMES", "tramas de silencio por defecto")]),
        ("live", live, [("MAX_QUEUE", "elementos en cola"), ("MAX_AGE", "segundos")]),
        ("hex_api", hex_api, [("SUPPORTED_API_VERSION", "versión de API")]),
        ("signaling", signaling, [("ROOM_TTL", "segundos por sala"), ("MAX_ROOMS", "salas"),
                                   ("MAX_MESSAGE", "bytes por mensaje"), ("MAX_MESSAGES", "mensajes por participante")]),
    ]:
        for name, unit in settings:
            lines.append(f"| [`{name}`](../voxbridge/{module}.py) | {constant(tree, name)} | {unit} |")
    lines += ["", "## Rutas explícitas del servidor móvil", "",
              "Registro de [aiohttp](../voxbridge/signaling.py). Los métodos GET también pueden iniciar conexiones WebSocket.",
              "Consulta las operaciones de `/pair/{action}` en [Pairing.handle](../voxbridge/pairing.py).",
              "Estas rutas pertenecen al servicio móvil. Studio mantiene su API de administración en loopback.",
              "", "| Método | Ruta | Manejador |", "|---|---|---|"]
    for method, path, handler in mobile_routes(signaling):
        lines.append(f"| `{method}` | `{path}` | `{handler}` |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail on stale documentation")
    args = parser.parse_args()
    content = render()
    if args.check:
        if not REFERENCE.exists() or REFERENCE.read_text(encoding="utf-8") != content:
            raise SystemExit("Run python3 scripts/update_architecture.py and commit docs/runtime-reference.md")
    else:
        REFERENCE.write_text(content, encoding="utf-8")
