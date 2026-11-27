"""Prueba del bucle (Agente.turno) con un modelo SIMULADO que devuelve respuestas preparadas.

Sirve para comprobar cada mecanismo del harness sin depender de lo que escriba el LLM real:
confirmaciones, errores devueltos al modelo, repeticiones, límite de pasos y conversación.

    python3 src/test_bucle.py
"""
import tempfile

import agente as modulo
from agente import MAX_PASOS, Agente


def llamada(nombre, **args):
    cuerpo = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in args.items())
    return f"<tool_call>\n<function={nombre}>\n{cuerpo}</function>\n"


def preparar(salidas, confirmar=True, notas=None):
    """Crea un agente en una carpeta temporal cuyo 'modelo' devuelve las salidas indicadas, en orden."""
    carpeta = tempfile.mkdtemp()
    cola = list(salidas)

    def completar_falso(prompt, stop=(), **_):
        texto = cola.pop(0)
        parada = "</tool_call>" if "<tool_call>" in texto else ""
        return {"texto": texto, "motivo": "parada" if parada else "fin", "parada": parada, "tokens": 0, "ms": 0}

    modulo.completar = completar_falso
    avisos = []
    a = Agente(carpeta, confirmar=lambda pregunta: confirmar, avisar=avisos.append)
    for titulo, texto in (notas or {}).items():
        a.notas.crear_nota(titulo, texto)
    return a, avisos, carpeta


def comprobar(nombre, condicion):
    print(f"{'OK   ' if condicion else 'FALLO'} {nombre}")
    return condicion


resultados = []

# 1. Lectura normal: llama a leer_nota y luego responde con el contenido real
a, avisos, d = preparar([llamada("leer_nota", titulo="viajes"), "La nota dice: Lisboa en mayo."],
                        notas={"viajes": "Lisboa en mayo"})
resp, traza = a.turno("¿Qué pone en viajes?")
resultados.append(comprobar("lectura: ejecuta leer_nota y responde",
                            traza[0]["resultado"] == "Lisboa en mayo" and "Lisboa" in resp))
resultados.append(comprobar("avisos: pensando + usando la herramienta con argumentos",
                            "pensando" in avisos and "usando leer_nota(titulo='viajes')" in avisos))

# 2. Sin herramientas cuando no hacen falta
a, _, _ = preparar(["¡Hola! Puedo listar, leer, crear y borrar tus notas."])
resp, traza = a.turno("Hola")
resultados.append(comprobar("saludo: responde en 1 paso sin herramientas", len(traza) == 1))

# 3. Nota que no existe: el error vuelve al modelo y este lo explica
a, _, _ = preparar([llamada("leer_nota", titulo="recetas"), "No existe ninguna nota llamada recetas."])
resp, traza = a.turno("Lee recetas")
resultados.append(comprobar("nota inexistente: error devuelto al modelo",
                            traza[0]["resultado"].startswith("Error: no existe")))

# 4. Borrar con confirmación DENEGADA: no se ejecuta
a, avisos, d = preparar([llamada("borrar_nota", titulo="compra"), "De acuerdo, no la borro."],
                        confirmar=False, notas={"compra": "leche"})
resp, traza = a.turno("Borra compra")
resultados.append(comprobar("borrar denegado: la nota sigue existiendo", a.notas.existe("compra")))
resultados.append(comprobar("borrar denegado: aviso 'esperando confirmación'", "esperando confirmación" in avisos))

# 5. Borrar con confirmación ACEPTADA
a, _, _ = preparar([llamada("borrar_nota", titulo="compra"), "Borrada."], notas={"compra": "leche"})
a.turno("Borra compra")
resultados.append(comprobar("borrar confirmado: la nota desaparece", not a.notas.existe("compra")))

# 6. Crear nota NUEVA: sin confirmación. Reemplazar una EXISTENTE: con confirmación
a, _, _ = preparar([llamada("crear_nota", titulo="ideas", texto="uno"), "Creada."])
_, traza = a.turno("Crea ideas")
resultados.append(comprobar("crear nueva: no pide confirmación", "confirmacion" not in traza[0]))
a, _, _ = preparar([llamada("crear_nota", titulo="ideas", texto="dos"), "No la cambio."],
                   confirmar=False, notas={"ideas": "uno"})
_, traza = a.turno("Cambia ideas")
resultados.append(comprobar("reemplazar existente: pide confirmación y, denegada, no cambia",
                            "confirmacion" in traza[0] and a.notas.leer_nota("ideas") == "uno"))

# 7. Llamada mal escrita y herramienta inexistente: no se ejecutan, el error vuelve al modelo
a, _, _ = preparar(["<tool_call>\nleer_nota(viajes)\n", llamada("editar_nota", titulo="x"),
                    llamada("listar_notas"), "No tienes notas."])
resp, traza = a.turno("¿Qué notas hay?")
resultados.append(comprobar("mal escrita y herramienta inexistente: errores devueltos y luego se corrige",
                            traza[0]["resultado"].startswith("Error: llamada mal escrita")
                            and "no existe" in traza[1]["resultado"] and traza[2]["resultado"] == "No hay notas."))

# 8. Repetición: la misma llamada dos veces sin cambios -> se corta
a, avisos, _ = preparar([llamada("listar_notas"), llamada("listar_notas"), "nunca se llega aquí"])
resp, traza = a.turno("Lista")
resultados.append(comprobar("repetición: se corta y se avisa", "repetido" in resp and len(traza) == 2))

# 9. Leer de nuevo DESPUÉS de cambiar la nota no es repetición
a, _, _ = preparar([llamada("leer_nota", titulo="n"), llamada("crear_nota", titulo="n", texto="b"),
                    llamada("leer_nota", titulo="n"), "Ahora pone b."], notas={"n": "a"})
resp, traza = a.turno("Cambia n a b y comprueba")
resultados.append(comprobar("releer tras un cambio: no se considera repetición", len(traza) == 4))

# 10. Límite de pasos
a, _, _ = preparar([llamada("leer_nota", titulo=f"n{i}") for i in range(MAX_PASOS)])
resp, traza = a.turno("Lee muchas")
resultados.append(comprobar(f"límite: se para tras {MAX_PASOS} pasos", len(traza) == MAX_PASOS and "máximo" in resp))

# 11. Conversación entre peticiones
a, _, _ = preparar(["Hola, Yesica.", "Te llamas Yesica."])
a.turno("Me llamo Yesica")
_, traza = a.turno("¿Cómo me llamo?")
resultados.append(comprobar("conversación: la segunda petición incluye la primera",
                            "Me llamo Yesica" in traza[0]["prompt"] and "Hola, Yesica." in traza[0]["prompt"]))

# 12. Herramienta propia renombrar_nota: conserva el contenido, sin confirmación
a, avisos, _ = preparar([llamada("renombrar_nota", titulo="compra", nuevo_titulo="supermercado"), "Hecho."],
                        notas={"compra": "leche"})
_, traza = a.turno("Renombra compra a supermercado")
resultados.append(comprobar("renombrar: conserva el contenido y no pide confirmación",
                            a.notas.leer_nota("supermercado") == "leche" and not a.notas.existe("compra")
                            and "confirmacion" not in traza[0]))

# 13. renombrar_nota a un título que ya existe: no reemplaza nada, error devuelto al modelo
a, _, _ = preparar([llamada("renombrar_nota", titulo="a", nuevo_titulo="b"), "No se puede."],
                   notas={"a": "uno", "b": "dos"})
_, traza = a.turno("Renombra a como b")
resultados.append(comprobar("renombrar a un título existente: error y nada se pierde",
                            traza[0]["resultado"].startswith("Error: no se puede renombrar")
                            and a.notas.leer_nota("a") == "uno" and a.notas.leer_nota("b") == "dos"))

print(f"\n{sum(resultados)}/{len(resultados)} comprobaciones correctas")
