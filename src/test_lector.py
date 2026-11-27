"""Prueba de la lectura de llamadas con salidas típicas del modelo (correctas y erróneas).

    python3 src/test_lector.py
"""
from formato import leer_respuesta
from notas import HERRAMIENTAS

CASOS = [
    ("respuesta final", "La nota viajes dice: Lisboa en mayo.", "final"),
    ("respuesta con <think> propio", "<think>\nvoy a contestar\n</think>\n\nNo tienes notas.", "final"),
    ("llamada correcta", "<tool_call>\n<function=leer_nota>\n<parameter=titulo>\nviajes\n</parameter>\n</function>\n",
     "llamada"),
    ("texto antes de la llamada", "Voy a mirarlo.\n\n<tool_call>\n<function=listar_notas>\n</function>\n", "llamada"),
    ("texto de varias líneas", "<tool_call>\n<function=crear_nota>\n<parameter=titulo>\nideas\n</parameter>\n"
     "<parameter=texto>\nuno\ndos\n</parameter>\n</function>\n", "llamada"),
    ("herramienta inexistente", "<tool_call>\n<function=editar_nota>\n<parameter=titulo>\nx\n</parameter>\n</function>\n",
     "error"),
    ("falta un argumento", "<tool_call>\n<function=crear_nota>\n<parameter=titulo>\nx\n</parameter>\n</function>\n",
     "error"),
    ("argumento que sobra", "<tool_call>\n<function=leer_nota>\n<parameter=titulo>\nx\n</parameter>\n"
     "<parameter=color>\nazul\n</parameter>\n</function>\n", "error"),
    ("sin <function=>", "<tool_call>\nleer_nota(titulo='viajes')\n", "error"),
    ("parámetro sin cerrar", "<tool_call>\n<function=leer_nota>\n<parameter=titulo>\nviajes\n", "error"),
]

if __name__ == "__main__":
    bien = 0
    for nombre, salida, esperado in CASOS:
        r = leer_respuesta(salida, HERRAMIENTAS)
        ok = r["tipo"] == esperado
        bien += ok
        detalle = r.get("error") or (f"{r['name']}({r['arguments']})" if r["tipo"] == "llamada" else repr(r["texto"]))
        print(f"{'OK  ' if ok else 'FALLO'} {nombre:28s} -> {r['tipo']:8s} {detalle}")
    print(f"\n{bien}/{len(CASOS)} casos como se esperaba")
