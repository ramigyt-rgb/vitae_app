"""Foja Quirúrgica: las cuatro partes y sus campos (datos, no código).

Ramiro: «menos papel». La foja se imprime en **una sola hoja doble faz**: de un lado el cirujano (historia clínica
de ingreso + protocolo quirúrgico con las indicaciones) y del otro el anestesista (foja preanestésica + foja
anestésica). Cada parte se ve y se imprime también por separado, para entregarle a cada profesional la suya.

Tipos de campo: ``texto``, ``largo``, ``fecha``, ``hora``, ``numero``, ``opcion``, ``multi``, ``si_no``, ``tabla`` y
``titulo``. ``ancho`` sobre 4 columnas. ``de`` = valor inicial (dato de la foja, del paciente o del equipo).
"""
from __future__ import annotations

from typing import Any

CIRUJANO = "Cirujano"
ANESTESISTA = "Anestesista"
INSTRUMENTADORA = "Instrumentadora"
CIRCULANTE = "Circulante"
ADMINISTRACION = "Administración"
ROLES = [CIRUJANO, ANESTESISTA, INSTRUMENTADORA, CIRCULANTE, ADMINISTRACION]

# Integrantes de cada foja: columna en foja_quirurgica → (etiqueta, rol)
EQUIPO = [
    ("cirujano", "Cirujano", CIRUJANO),
    ("ayudante", "1er ayudante", CIRUJANO),
    ("anestesista", "Anestesista", ANESTESISTA),
    ("instrumentadora", "Instrumentadora", INSTRUMENTADORA),
    ("circulante", "Circulante", CIRCULANTE),
]

SI_NO = ["Sí", "No"]
SEXOS = ["Femenino", "Masculino", "X"]
ANESTESIAS = ["General", "Local", "Sedación", "Raquídea", "Peridural", "–"]

PACIENTE: list[dict[str, Any]] = [
    {"k": "apellido_nombre", "t": "texto", "l": "Apellido y nombre", "ancho": 2, "obligatorio": True},
    {"k": "dni", "t": "texto", "l": "DNI"},
    {"k": "fecha_nac", "t": "fecha", "l": "Fecha de nacimiento"},
    {"k": "sexo", "t": "opcion", "l": "Sexo", "op": SEXOS},
    {"k": "obra_social", "t": "texto", "l": "Obra social"},
    {"k": "plan", "t": "texto", "l": "Plan"},
    {"k": "afiliado", "t": "texto", "l": "N° de afiliado"},
    {"k": "hc", "t": "texto", "l": "N° HC", "ayuda": "Si queda vacío, se usa el DNI."},
    {"k": "telefono", "t": "texto", "l": "Teléfono"},
    {"k": "peso", "t": "numero", "l": "Peso (kg)"},
    {"k": "talla", "t": "numero", "l": "Talla (cm)"},
]

MED_PREANESTESICA = ["Diclofenac", "Ketorolac", "Dexametasona", "Cefalotina", "Cefazolina", "Midazolam",
                     "Metoclopramida", "Ondansetrón", "Fentanilo", "Ranitidina", "Otra"]
DROGAS = ["Propofol", "Fentanilo", "Remifentanilo", "Midazolam", "Ketamina", "Sevofluorano", "Succinilcolina",
          "Atracurio", "Rocuronio", "Pancuronio", "Morfina", "Nalbufina", "Atropina", "Etilefrina", "Efedrina",
          "Lidocaína", "Bupivacaína", "Ondansetrón", "Metoclopramida", "Dexametasona", "Neostigmina", "Oxitocina",
          "Sol. fisiológica", "Ringer lactato", "O₂", "Otra"]
TECNICAS = ["Anestesia general balanceada", "TIVA", "Sedación", "Raquídea", "Peridural", "Bloqueo regional",
            "Local + sedación", "IOT", "Máscara laríngea", "Máscara facial", "ARM", "Canalización EV",
            "Ojos protegidos"]
MONITOREO = ["Oximetría", "PNI", "Cardioscopía", "Capnografía", "Temperatura", "Diuresis", "BIS",
             "Relajación muscular"]
MODIFICADORES = ["Fin de semana (sáb 13 h – lun 7 h)", "Feriado", "Edad ≤ 3 o ≥ 70 años", "Intervención múltiple",
                 "Intervención suspendida", "Anestesiólogo externo", "No nomenclada"]
ENFERMEDADES = ["HTA", "Diabetes", "Cardiopatía", "Arritmia", "Asma", "EPOC", "Tiroides", "Renal", "Hepática",
                "Neurológica", "Coagulopatía", "Anemia", "Obesidad", "Reflujo / gastritis", "Apnea del sueño",
                "Oncológica"]
EXPERIENCIAS = ["Intubación difícil", "Náuseas y vómitos", "Despertar prolongado", "Reacción alérgica",
                "Hipertermia maligna"]
MALLAMPATI = ["I", "II", "III", "IV"]
ASA = ["I", "II", "III", "IV", "V", "E"]

PARTES: list[dict[str, Any]] = [
    {"k": "ingreso", "titulo": "Historia clínica de ingreso", "corto": "Historia clínica", "rol": CIRUJANO,
     "lado": 1, "firma": "Médico tratante",
     "campos": [
         {"k": "fecha", "t": "fecha", "l": "Fecha", "de": "foja.fecha"},
         {"k": "hora", "t": "hora", "l": "Hora", "de": "foja.hora"},
         {"k": "medico_cabecera", "t": "texto", "l": "Médico de cabecera", "ancho": 2},
         {"k": "motivo", "t": "largo", "l": "Motivo de consulta", "ancho": 4, "filas": 2, "obligatorio": True},
         {"k": "enfermedad_actual", "t": "largo", "l": "Enfermedad actual", "ancho": 4, "filas": 2},
         {"k": "antecedentes", "t": "largo", "l": "Antecedentes personales (patológicos, quirúrgicos, gineco-obstétricos)",
          "ancho": 4, "filas": 2},
         {"k": "medicacion", "t": "largo", "l": "Medicación habitual", "ancho": 2, "filas": 2},
         {"k": "alergias", "t": "largo", "l": "Alergias", "ancho": 2, "filas": 2},
         {"k": "examen_fisico", "t": "largo", "l": "Examen físico", "ancho": 4, "filas": 3},
         {"k": "examenes", "t": "largo", "l": "Exámenes complementarios", "ancho": 2, "filas": 2},
         {"k": "impresion", "t": "largo", "l": "Impresión diagnóstica", "ancho": 2, "filas": 2, "obligatorio": True},
         {"k": "plan", "t": "largo", "l": "Plan / tratamiento", "ancho": 4, "filas": 1},
     ]},
    {"k": "protocolo", "titulo": "Protocolo quirúrgico", "corto": "Protocolo quirúrgico", "rol": CIRUJANO, "lado": 1,
     "firma": "Cirujano",
     "campos": [
         {"k": "cirujano", "t": "texto", "l": "Cirujano", "de": "equipo.cirujano", "ancho": 2},
         {"k": "ayudante", "t": "texto", "l": "1er ayudante", "de": "equipo.ayudante", "ancho": 2},
         {"k": "instrumentadora", "t": "texto", "l": "Instrumentadora", "de": "equipo.instrumentadora", "ancho": 2},
         {"k": "circulante", "t": "texto", "l": "Circulante", "de": "equipo.circulante", "ancho": 2},
         {"k": "fecha", "t": "fecha", "l": "Fecha", "de": "foja.fecha"},
         {"k": "hora_comienzo", "t": "hora", "l": "Comienzo", "de": "foja.hora"},
         {"k": "hora_termino", "t": "hora", "l": "Término"},
         {"k": "anestesia", "t": "opcion", "l": "Anestesia", "op": ANESTESIAS, "de": "foja.tipo_anestesia"},
         {"k": "diagnostico", "t": "texto", "l": "Diagnóstico", "ancho": 4},
         {"k": "procedimiento", "t": "texto", "l": "Procedimiento realizado", "de": "foja.procedimiento", "ancho": 4,
          "obligatorio": True},
         {"k": "descripcion", "t": "largo", "l": "Descripción y hallazgos", "ancho": 4, "filas": 7, "obligatorio": True},
         {"k": "complicaciones", "t": "texto", "l": "Complicaciones", "ancho": 2},
         {"k": "sangrado", "t": "texto", "l": "Sangrado estimado"},
         {"k": "anatomia_patologica", "t": "si_no", "l": "Anatomía patológica"},
         {"k": "indicaciones", "t": "largo", "l": "Indicaciones postoperatorias", "ancho": 4, "filas": 4},
     ]},
    {"k": "preanestesica", "titulo": "Foja preanestésica", "corto": "Preanestésica", "rol": ANESTESISTA, "lado": 2,
     "firma": "Anestesiólogo",
     "campos": [
         {"k": "fecha", "t": "fecha", "l": "Fecha", "de": "hoy"},
         {"k": "peso", "t": "numero", "l": "Peso (kg)", "de": "paciente.peso"},
         {"k": "talla", "t": "numero", "l": "Talla (cm)", "de": "paciente.talla"},
         {"k": "asa", "t": "opcion", "l": "ASA", "op": ASA},
         {"k": "enfermedades", "t": "multi", "l": "Antecedentes", "op": ENFERMEDADES, "ancho": 4},
         {"k": "antecedentes", "t": "largo", "l": "Detalle de antecedentes", "ancho": 4, "filas": 1},
         {"k": "medicacion", "t": "largo", "l": "Medicación actual", "ancho": 2, "filas": 1},
         {"k": "alergias", "t": "largo", "l": "Alergias", "ancho": 2, "filas": 1},
         {"k": "habitos", "t": "multi", "l": "Hábitos", "op": ["Tabaquismo", "Alcohol", "Drogas"], "ancho": 2},
         {"k": "experiencias", "t": "multi", "l": "Complicaciones anestésicas previas", "op": EXPERIENCIAS, "ancho": 2},
         {"k": "cirugias_previas", "t": "texto", "l": "Cirugías / anestesias previas", "ancho": 4},
         {"k": "mallampati", "t": "opcion", "l": "Mallampati", "op": MALLAMPATI},
         {"k": "intubacion_dificil", "t": "si_no", "l": "Vía aérea difícil prevista"},
         {"k": "apertura_bucal", "t": "texto", "l": "Apertura bucal / DTM"},
         {"k": "dentadura", "t": "texto", "l": "Dentadura"},
         {"k": "ayuno", "t": "texto", "l": "Ayuno"},
         {"k": "embarazo", "t": "si_no", "l": "Embarazo"},
         {"k": "profilaxis_atb", "t": "si_no", "l": "Profilaxis antibiótica"},
         {"k": "heparina", "t": "si_no", "l": "Heparina profiláctica"},
         {"k": "laboratorio", "t": "largo", "l": "Laboratorio", "ancho": 2, "filas": 1},
         {"k": "cardiologico", "t": "largo", "l": "ECG / riesgo cardiológico", "ancho": 2, "filas": 1},
         {"k": "conclusion", "t": "largo", "l": "Conclusión / plan anestésico", "ancho": 4, "filas": 2,
          "obligatorio": True},
     ]},
    {"k": "anestesia", "titulo": "Foja anestésica", "corto": "Anestésica", "rol": ANESTESISTA, "lado": 2,
     "firma": "Anestesiólogo",
     "campos": [
         {"k": "tecnicas", "t": "multi", "l": "Técnica", "op": TECNICAS, "ancho": 4},
         {"k": "posicion", "t": "texto", "l": "Posición", "ancho": 2},
         {"k": "modificadores", "t": "multi", "l": "Modificadores", "op": MODIFICADORES, "ancho": 2},
         {"k": "inicio_anestesia", "t": "hora", "l": "Inicio anestesia"},
         {"k": "inicio_cirugia", "t": "hora", "l": "Inicio cirugía"},
         {"k": "fin_cirugia", "t": "hora", "l": "Fin cirugía"},
         {"k": "fin_anestesia", "t": "hora", "l": "Fin anestesia"},
         {"k": "med_preanestesica", "t": "tabla", "l": "Medicación preanestésica", "en_linea": True,
          "cols": [{"k": "droga", "l": "Droga", "t": "opcion", "op": MED_PREANESTESICA},
                   {"k": "dosis", "l": "Dosis", "t": "texto"}]},
         {"k": "drogas", "t": "tabla", "l": "Drogas y líquidos", "en_linea": True,
          "cols": [{"k": "hora", "l": "Hora", "t": "hora"}, {"k": "droga", "l": "Droga", "t": "opcion", "op": DROGAS},
                   {"k": "dosis", "l": "Dosis", "t": "texto"}]},
         {"k": "t_signos", "t": "titulo", "l": "Signos vitales"},
         {"k": "ta_inicio", "t": "texto", "l": "TA inicio"},
         {"k": "fc_inicio", "t": "numero", "l": "FC inicio"},
         {"k": "sat_inicio", "t": "numero", "l": "Sat O₂ inicio"},
         {"k": "estable", "t": "si_no", "l": "Hemodinamia estable"},
         {"k": "ta_fin", "t": "texto", "l": "TA final"},
         {"k": "fc_fin", "t": "numero", "l": "FC final"},
         {"k": "sat_fin", "t": "numero", "l": "Sat O₂ final"},
         {"k": "eventos", "t": "texto", "l": "Eventos"},
         {"k": "signos", "t": "tabla", "l": "Registros intermedios (opcional)", "grafico": True,
          "cols": [{"k": "hora", "l": "Hora", "t": "hora"}, {"k": "tas", "l": "TAS", "t": "numero"},
                   {"k": "tad", "l": "TAD", "t": "numero"}, {"k": "fc", "l": "FC", "t": "numero"},
                   {"k": "sat", "l": "Sat O₂", "t": "numero"}, {"k": "co2", "l": "EtCO₂", "t": "numero"},
                   {"k": "temp", "l": "T °C", "t": "numero"}]},
         {"k": "monitoreo", "t": "multi", "l": "Monitoreo", "op": MONITOREO, "ancho": 4},
         {"k": "liquidos", "t": "texto", "l": "Líquidos totales", "ancho": 2},
         {"k": "perdidas", "t": "texto", "l": "Pérdidas / diuresis", "ancho": 2},
         {"k": "recuperacion", "t": "largo", "l": "Recuperación / indicaciones postanestésicas", "ancho": 4,
          "filas": 2},
     ]},
]
PARTES.append(
    {"k": "consumo", "titulo": "Medicamentos y descartables", "corto": "Consumo", "rol": CIRCULANTE, "lado": 2,
     "firma": "Circulante", "plantilla_de": "cirujano",
     "campos": [
         {"k": "items", "t": "consumo", "l": "Usados en la cirugía", "ancho": 4},
         {"k": "observaciones", "t": "texto", "l": "Observaciones", "ancho": 4},
     ]})
POR_CLAVE = {p["k"]: p for p in PARTES}
ORDEN = [p["k"] for p in PARTES]
LADOS = {1: ("Cirujano", ["ingreso", "protocolo"]), 2: ("Anestesista", ["preanestesica", "anestesia", "consumo"])}
# lo que nunca se copia a una plantilla (es de cada cirugía)
NO_PLANTILLA = {"fecha", "hora", "hora_comienzo", "hora_termino", "inicio_anestesia", "inicio_cirugia",
                "fin_cirugia", "fin_anestesia", "peso", "talla", "cirujano", "ayudante", "instrumentadora",
                "circulante", "procedimiento", "anestesia", "signos", "ta_inicio", "fc_inicio", "sat_inicio",
                "ta_fin", "fc_fin", "sat_fin", "eventos", "motivo", "enfermedad_actual", "antecedentes",
                "medicacion", "alergias", "cirugias_previas", "medico_cabecera", "embarazo", "ayuno",
                "observaciones", "enfermedades", "habitos", "experiencias", "asa", "mallampati",
                "intubacion_dificil", "apertura_bucal", "dentadura", "laboratorio", "cardiologico"}


def parte(k: str) -> dict[str, Any]:
    return POR_CLAVE[k]


def campos_que_guardan(p: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in p["campos"] if c["t"] != "titulo"]
