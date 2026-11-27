"""Prueba del traductor: compara construir_prompt con la plantilla oficial del modelo.

La plantilla se renderiza con jinja2 SOLO en esta prueba, para comprobar que el traductor
produce exactamente el mismo texto. El asistente no usa jinja2 ni la plantilla.

    pip install jinja2
    python3 src/test_formato.py
"""
import json
from pathlib import Path

import jinja2

from formato import construir_prompt
from notas import HERRAMIENTAS

PLANTILLA = Path(__file__).resolve().parent.parent / "chat_template.jinja"


def plantilla_oficial(mensajes):
    entorno = jinja2.Environment(trim_blocks=True, lstrip_blocks=True)   # opciones de Hugging Face
    entorno.filters["tojson"] = lambda x, **_: json.dumps(x, ensure_ascii=False)

    def raise_exception(msg):
        raise ValueError(msg)

    entorno.globals["raise_exception"] = raise_exception
    plantilla = entorno.from_string(PLANTILLA.read_text(encoding="utf-8"))
    herramientas = [{"type": "function", "function": h} for h in HERRAMIENTAS]
    return plantilla.render(messages=mensajes, tools=herramientas, add_generation_prompt=True)


SISTEMA = {"role": "system", "content": "Eres un asistente que gestiona las notas del usuario."}
CASOS = {
    "una petición sin herramientas": [
        SISTEMA, {"role": "user", "content": "Hola, ¿qué sabes hacer?"}],
    "una llamada (ejemplo del enunciado)": [
        SISTEMA, {"role": "user", "content": "¿Qué pone en la nota viajes?"},
        {"role": "assistant", "content": "", "tool_calls": [{"name": "leer_nota", "arguments": {"titulo": "viajes"}}]},
        {"role": "tool", "content": "Lisboa en mayo, tren a las 8"}],
    "varias llamadas seguidas y error devuelto": [
        SISTEMA, {"role": "user", "content": "Lee la nota compras"},
        {"role": "assistant", "content": "", "tool_calls": [{"name": "leer_nota", "arguments": {"titulo": "compras"}}]},
        {"role": "tool", "content": "Error: no existe la nota \"compras\""},
        {"role": "assistant", "content": "", "tool_calls": [{"name": "listar_notas", "arguments": {}}]},
        {"role": "tool", "content": "compra, viajes"}],
    "confirmación denegada": [
        SISTEMA, {"role": "user", "content": "Borra la nota compra"},
        {"role": "assistant", "content": "", "tool_calls": [{"name": "borrar_nota", "arguments": {"titulo": "compra"}}]},
        {"role": "tool", "content": "Error: el usuario no ha confirmado la acción, no se ha ejecutado."}],
    "dos peticiones en la misma sesión": [
        SISTEMA, {"role": "user", "content": "¿Qué notas tengo?"},
        {"role": "assistant", "content": "", "tool_calls": [{"name": "listar_notas", "arguments": {}}]},
        {"role": "tool", "content": "compra"},
        {"role": "assistant", "content": "Tienes una nota: compra."},
        {"role": "user", "content": "Crea una nota ideas con dos líneas"},
        {"role": "assistant", "content": "La creo.",
         "tool_calls": [{"name": "crear_nota", "arguments": {"titulo": "ideas", "texto": "uno\ndos"}}]},
        {"role": "tool", "content": "Nota \"ideas\" creada."}],
    "dos llamadas en el mismo turno": [
        SISTEMA, {"role": "user", "content": "Lee compra y viajes"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"name": "leer_nota", "arguments": {"titulo": "compra"}},
            {"name": "leer_nota", "arguments": {"titulo": "viajes"}}]},
        {"role": "tool", "content": "leche, pan"}, {"role": "tool", "content": "Lisboa en mayo"}],
}

if __name__ == "__main__":
    fallos = 0
    for nombre, mensajes in CASOS.items():
        igual = construir_prompt(mensajes, HERRAMIENTAS) == plantilla_oficial(mensajes)
        fallos += not igual
        print(f"{'IGUAL   ' if igual else 'DISTINTO'}  {nombre}")
    print(f"\n{len(CASOS) - fallos}/{len(CASOS)} casos idénticos a la plantilla oficial")
    print("\nEjemplo (segundo paso del ejemplo del enunciado):\n")
    print(construir_prompt(CASOS["una llamada (ejemplo del enunciado)"], HERRAMIENTAS))
