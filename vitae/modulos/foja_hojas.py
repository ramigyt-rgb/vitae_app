"""Foja Quirúrgica: qué hojas tiene, qué campos lleva cada una y quién la completa.

Todo se define acá (datos, no código), así la pantalla, el PDF y las validaciones salen de la misma lista. Es la
carpeta en papel que se usaba hasta ahora, en el mismo orden:

 1. Carátula                     6. Foja quirúrgica (protocolo)
 2. Informe de hospitalización   7. Ficha anestésica (va junto con la 6)
 3. Consentimiento               8. Foja preanestésica
 4-5. Historia clínica de ingreso 9. Hoja de enfermería
                                 10. Indicaciones médicas
                                 11. Listado de verificación de la seguridad de la cirugía (OMS)

Tipos de campo: ``texto``, ``largo``, ``fecha``, ``hora``, ``numero``, ``opcion`` (una), ``multi`` (varias),
``si_no``, ``tabla`` (filas con columnas), ``checks`` (listado de verificación) y ``titulo`` (subtítulo, no
guarda nada). ``de`` = de dónde se completa solo al abrir la hoja la primera vez (dato del paciente o de la foja).
"""
from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# Roles del equipo (cada profesional tiene uno en «Equipo»)
# ---------------------------------------------------------------------------
ADMINISTRACION = "Administración"
CIRUJANO = "Cirujano"
ANESTESISTA = "Anestesista"
INSTRUMENTADORA = "Instrumentadora"
CIRCULANTE = "Circulante"
ENFERMERIA = "Enfermería"
ROLES = [CIRUJANO, ANESTESISTA, INSTRUMENTADORA, CIRCULANTE, ENFERMERIA, ADMINISTRACION]

# Integrantes de cada foja (columna en foja_quirurgica → rol que puede ir ahí)
EQUIPO = [
    ("cirujano", "Cirujano", CIRUJANO),
    ("ayudante", "1er ayudante", CIRUJANO),
    ("anestesista", "Anestesista", ANESTESISTA),
    ("instrumentadora", "Instrumentadora", INSTRUMENTADORA),
    ("circulante", "Circulante", CIRCULANTE),
    ("enfermeria", "Enfermería", ENFERMERIA),
]

SI_NO = ["Sí", "No"]
SEXOS = ["Femenino", "Masculino", "X"]

# ---------------------------------------------------------------------------
# Datos del paciente (se cargan una vez y van a todas las hojas)
# ---------------------------------------------------------------------------
PACIENTE: list[dict[str, Any]] = [
    {"k": "apellido_nombre", "t": "texto", "l": "Apellido y nombre", "ancho": 2, "obligatorio": True},
    {"k": "dni", "t": "texto", "l": "DNI", "obligatorio": True},
    {"k": "hc", "t": "texto", "l": "N° HC", "ayuda": "Si queda vacío, se usa el DNI."},
    {"k": "fecha_nac", "t": "fecha", "l": "Fecha de nacimiento"},
    {"k": "sexo", "t": "opcion", "l": "Sexo", "op": SEXOS},
    {"k": "estado_civil", "t": "opcion", "l": "Estado civil",
     "op": ["Soltera/o", "Casada/o", "Unión convivencial", "Divorciada/o", "Viuda/o"]},
    {"k": "telefono", "t": "texto", "l": "Teléfono"},
    {"k": "domicilio", "t": "texto", "l": "Domicilio", "ancho": 2},
    {"k": "localidad", "t": "texto", "l": "Localidad"},
    {"k": "obra_social", "t": "texto", "l": "Obra social"},
    {"k": "plan", "t": "texto", "l": "Plan"},
    {"k": "coseguro", "t": "texto", "l": "Coseguro"},
    {"k": "afiliado", "t": "texto", "l": "N° de afiliado"},
    {"k": "autorizacion", "t": "texto", "l": "N° de autorización"},
    {"k": "peso", "t": "numero", "l": "Peso (kg)"},
    {"k": "talla", "t": "numero", "l": "Talla (cm)"},
    {"k": "t_familiar", "t": "titulo", "l": "Familiar responsable"},
    {"k": "familiar_nombre", "t": "texto", "l": "Apellido y nombre", "ancho": 2},
    {"k": "familiar_telefono", "t": "texto", "l": "Teléfono"},
    {"k": "familiar_domicilio", "t": "texto", "l": "Domicilio", "ancho": 3},
]

# ---------------------------------------------------------------------------
# Textos fijos
# ---------------------------------------------------------------------------
CONSENTIMIENTO_TEXTO = [
    "Por la presente autorizo al Dr./Dra. {medico} y a su equipo profesional a efectuar al paciente arriba nombrado "
    "las siguientes operaciones o procedimientos médicos, diagnósticos o terapéuticos: {procedimientos}.",
    "Se me ha explicado en forma clara, precisa y en términos comprensibles su alcance y significado. Declaro haber "
    "comprendido perfectamente la naturaleza y el propósito del procedimiento, y se me ha informado y he comprendido "
    "también los beneficios esperados y las eventuales complicaciones (por causas conocidas o desconocidas) propias del "
    "procedimiento a emplear o bien por reacciones de mi organismo imposibles de prever, las molestias concomitantes y "
    "los riesgos que puedan producirse, así como los posibles procedimientos alternativos.",
    "Asimismo, se me instó a realizar todas las preguntas relativas a los aspectos del procedimiento a realizarme y se "
    "me han explicado, no quedándome duda ni interrogante que no se me haya evacuado y aclarado en términos que comprendo "
    "perfectamente.",
    "Reconozco que durante el curso de la intervención o procedimiento médico pueden presentarse condiciones imprevistas "
    "que hagan necesarias intervenciones adicionales diferentes de las acordadas; por lo tanto, autorizo desde ahora que "
    "sean efectuadas por el profesional antes nombrado o por quien éste designe a su juicio. Esta autorización se "
    "extiende a remediar condiciones desconocidas por el profesional al momento de comenzar la intervención o "
    "procedimiento médico, diagnóstico y/o terapéutico.",
    "Comprendo asimismo, por habérseme explicado con toda claridad, que la administración de anestesia presenta riesgos "
    "y que la intolerancia a las sustancias necesarias para producirla excepcionalmente puede producir reacciones de "
    "gravedad.",
    "Autorizo al anestesiólogo actuante a administrar los anestésicos que él mismo determine, siguiendo los criterios "
    "que considere más convenientes.",
    "Soy consciente de que la práctica de la medicina no es una ciencia exacta y reconozco que, a pesar de que el "
    "profesional me ha informado adecuadamente el resultado deseado de la operación o procedimiento, no me garantiza su "
    "obtención, no habiéndose realizado ninguna promesa respecto de los resultados.",
    "Autorizo a que los datos consignados en la historia clínica sean utilizados en estudios y/o trabajos científicos, "
    "tanto prospectivos como retrospectivos.",
    "Suscribo el presente de conformidad ante testigo, habiendo sido informado de todos los detalles del procedimiento y "
    "luego de haber leído y comprendido lo anterior y de haberse completado todos los datos del texto antes de la firma.",
]

# Listado de verificación (adaptación OMS 2009): momento → [(quién confirma, [ítems])]
CHECKLIST: list[tuple[str, str, list[tuple[str, list[str]]]]] = [
    ("induccion", "Antes de la inducción de la anestesia · Ingreso del paciente", [
        ("Paciente · circulante confirma", [
            "Identidad", "Sitio quirúrgico", "Lado (si corresponde)", "Procedimiento",
            "Consentimiento informado firmado", "Ayuno según protocolo (si corresponde)",
            "Baño previo según protocolo", "Paciente no puede responder"]),
        ("Anestesista", [
            "Control del equipamiento de la anestesia", "Oxímetro de pulso colocado y funcionando",
            "Verificación de existencia de alergias conocidas", "Chequeo de vía aérea (riesgo de aspiración)",
            "Si existe riesgo, constatar que hay equipos y ayuda disponibles",
            "Profilaxis antibiótica en los últimos 60 minutos (si corresponde)"]),
        ("Cirujano", [
            "Equipo quirúrgico conoce comorbilidades del paciente", "Demarcación de sitio (si corresponde)",
            "Disponibilidad de estudios complementarios (si corresponde)",
            "Riesgo de hemorragia > 500 ml (7 ml/kg en niños)",
            "Si existe riesgo, accesos venosos y sangre disponibles"]),
        ("Instrumentador", ["Cirujano e instrumentadora verificaron los materiales protésicos necesarios"]),
        ("Circulante", ["Esterilidad del instrumental confirmada",
                        "Correcto funcionamiento de todos los equipos necesarios"]),
    ]),
    ("incision", "Antes de la incisión cutánea · Pausa quirúrgica", [
        ("Circulante confirma", [
            "Todos los miembros del equipo quirúrgico están presentes",
            "Todos los miembros se presentaron con nombre y función"]),
        ("Cirujano, circulante y anestesista confirman verbalmente", [
            "Identidad del paciente", "Sitio quirúrgico", "Procedimiento",
            "Control de decúbitos y fijación del paciente", "Previsión de eventos críticos"]),
        ("El cirujano revisa en voz alta con el equipo", [
            "Pasos críticos de la operación", "Posibles imprevistos", "Pérdida prevista de sangre"]),
        ("El anestesista revisa en voz alta con el equipo", [
            "Posibles problemas específicos del paciente"]),
    ]),
    ("salida", "Antes de la salida del paciente del quirófano · Previo al cierre", [
        ("Circulante confirma", [
            "Nombre del procedimiento realizado", "Recuento de instrumental, gasas y agujas correcto",
            "Rotulado de muestras correcto", "Problemas con el instrumental y los equipos (si los hubo, en observaciones)"]),
        ("Cirujano, anestesista y circulante", [
            "Revisaron los principales aspectos de la recuperación (indicaciones posquirúrgicas)",
            "Traspaso escrito de la medicación posquirúrgica", "Control de normotermia posoperatoria"]),
        ("Antes de la salida del quirófano", ["Parte quirúrgico completo", "Parte anestésico completo"]),
    ]),
]
CHECK_OPCIONES = ["Sí", "No", "N/C"]

# Ficha anestésica
MED_PREANESTESICA = ["Diclofenac", "Ketorolac", "Dexametasona", "Cefalotina", "Midazolam", "Metoclopramida",
                     "Fentanilo", "O₂ %"]
DROGAS = ["O₂ %", "Sevofluorano", "Sol. fisiológica", "Propofol", "Midazolam", "Ketamina", "Succinilcolina",
          "Atracurio", "Pancuronio", "Remifentanilo", "Morfina", "Nalbufina", "Atropina", "Etilefrina", "Lidocaína",
          "Bupivacaína", "Ondansetrón", "Metoclopramida", "Neostigmina", "Oxitocina", "Fentanilo", "Otra"]
TECNICAS = ["Canalización EV", "Anest. general balanceada", "TIVA", "Anest. neuroaxial raquídea",
            "Anest. neuroaxial peridural", "Anest. regional (bloqueo)", "IOT", "LMA", "ARM",
            "Ojos cubiertos y protegidos"]
MONITOREO = ["Parámetros clínicos", "Oxímetro de pulso", "PNI", "Cardioscopía", "Capnografía", "P. vía aérea",
             "PI", "PVC", "T °C esof./perif.", "Resp. por impedancia", "Gases espirados", "Diuresis",
             "Relajación muscular", "Wedge", "GC"]
MODIFICADORES = ["FDS sáb 13 h – lun 7 h", "Feriado 7 h – 7 h", "Edad ≤ 3 o ≥ 70", "Intervención múltiple",
                 "Intervención suspendida", "Anestesiólogo externo", "Intervención no nomenclada"]

# Foja preanestésica
MEDICACION_ACTUAL = ["Ansiolíticos (BZD)", "Analgésicos", "Antihipertensivos", "Antiarrítmicos", "Anticoagulantes",
                     "Antiagregantes", "Antiácidos", "Antidiabéticos", "Insulina", "Cardiotónicos", "Quimioterapia",
                     "Corticoides", "Radioterapia"]
ENFERMEDADES = ["HTA", "DBT", "Gastritis", "EPOC", "Asma", "Bronquitis", "Tos", "Hepáticas", "Renourinarias",
                "Cardíacas", "Dolor de pecho", "Palpitaciones", "Arritmias", "Claudicación", "Transfusiones",
                "Anemia", "Leucemia / linfoma", "Sangrado espontáneo", "Gripe", "Fiebre", "ACV",
                "Problemas del habla", "Convulsiones", "Calambres", "Memoria", "Visión", "Glaucoma",
                "Hipotiroidismo", "Hipertiroidismo", "Trast. suprarrenales"]
EXPERIENCIAS_ANESTESICAS = ["Intubación dificultosa", "Hipertermia maligna", "Retardo en despertar",
                            "Relajación muscular prolongada", "Dificultad ventilatoria", "TEP", "TVP",
                            "Náuseas y vómitos intra o postop.", "Intubación prolongada"]
MALLAMPATI = ["I", "II", "III", "IV"]
ASA = ["I", "II", "III", "IV", "V", "VI", "E"]


# ---------------------------------------------------------------------------
# Hojas
# ---------------------------------------------------------------------------
# firma: «digital» (la firma el responsable con firma digital certificada), «papel» (la firma el paciente en papel:
# se imprime y se sube el escaneo) o «» (no lleva firma).
HOJAS: list[dict[str, Any]] = [
    {"k": "caratula", "n": 1, "titulo": "Carátula", "rol": ADMINISTRACION, "firma": "", "campos": []},
    {"k": "hospitalizacion", "n": 2, "titulo": "Informe de hospitalización", "rol": ADMINISTRACION, "firma": "papel",
     "firma_texto": "Certificación de internación · firma del beneficiario, familiar o responsable",
     "campos": [
         {"k": "n_ingreso", "t": "texto", "l": "N° de ingreso (R.I.)", "de": "foja.numero"},
         {"k": "servicio", "t": "texto", "l": "Servicio", "def": "Quirófano"},
         {"k": "medico_tratante", "t": "texto", "l": "Médico tratante", "de": "equipo.cirujano", "ancho": 2},
         {"k": "diag_presuntivo", "t": "largo", "l": "Diagnóstico presuntivo", "ancho": 3},
         {"k": "ingreso_fecha", "t": "fecha", "l": "Ingreso · fecha", "de": "foja.fecha"},
         {"k": "ingreso_hora", "t": "hora", "l": "Ingreso · hora", "de": "foja.hora"},
         {"k": "pase_fecha", "t": "fecha", "l": "1° pase · fecha"},
         {"k": "pase_hora", "t": "hora", "l": "1° pase · hora"},
         {"k": "pase_servicio", "t": "texto", "l": "1° pase · servicio"},
         {"k": "egreso_fecha", "t": "fecha", "l": "Egreso · fecha"},
         {"k": "egreso_hora", "t": "hora", "l": "Egreso · hora"},
         {"k": "operacion", "t": "texto", "l": "Operación más importante", "de": "foja.procedimiento", "ancho": 2},
         {"k": "operacion_codigo", "t": "texto", "l": "Código"},
         {"k": "otras_operaciones", "t": "tabla", "l": "Otras operaciones",
          "cols": [{"k": "operacion", "l": "Operación", "t": "texto"}, {"k": "codigo", "l": "Código", "t": "texto"}]},
         {"k": "certifica_nombre", "t": "texto", "l": "Firma · aclaración (beneficiario o responsable)", "ancho": 2,
          "de": "paciente.apellido_nombre"},
         {"k": "observaciones", "t": "largo", "l": "Observaciones", "ancho": 3},
     ]},
    {"k": "consentimiento", "n": 3, "titulo": "Consentimiento informado", "rol": ADMINISTRACION, "firma": "papel",
     "firma_texto": "Firma del paciente o tutor y del testigo",
     "campos": [
         {"k": "medico", "t": "texto", "l": "Profesional que autoriza", "de": "equipo.cirujano", "ancho": 2},
         {"k": "fecha", "t": "fecha", "l": "Fecha", "de": "hoy"},
         {"k": "procedimientos", "t": "largo", "l": "Operaciones o procedimientos", "de": "foja.procedimiento",
          "ancho": 3},
         {"k": "hora", "t": "hora", "l": "Hora"},
         {"k": "lugar", "t": "texto", "l": "Lugar", "def": "Salta"},
         {"k": "firmante_nombre", "t": "texto", "l": "Firma · aclaración (paciente o tutor)",
          "de": "paciente.apellido_nombre", "ancho": 2},
         {"k": "firmante_dni", "t": "texto", "l": "DNI", "de": "paciente.dni"},
         {"k": "testigo_nombre", "t": "texto", "l": "Testigo · aclaración", "ancho": 2},
         {"k": "testigo_dni", "t": "texto", "l": "Testigo · DNI"},
     ]},
    {"k": "ingreso", "n": 4, "titulo": "Historia clínica de ingreso", "rol": CIRUJANO, "firma": "digital",
     "firma_texto": "Profesional actuante",
     "campos": [
         {"k": "fecha", "t": "fecha", "l": "Fecha de ingreso", "de": "foja.fecha"},
         {"k": "hora", "t": "hora", "l": "Hora", "de": "foja.hora"},
         {"k": "medico_cabecera", "t": "texto", "l": "Médico de cabecera"},
         {"k": "motivo", "t": "largo", "l": "Motivo de consulta", "ancho": 3},
         {"k": "enfermedad_actual", "t": "largo", "l": "Antecedentes de la enfermedad actual", "ancho": 3},
         {"k": "antecedentes", "t": "largo", "l": "Antecedentes personales", "ancho": 3},
         {"k": "medicacion", "t": "largo", "l": "Medicación habitual", "ancho": 3},
         {"k": "alergias", "t": "texto", "l": "Alergias", "ancho": 3},
         {"k": "t_examen", "t": "titulo", "l": "Examen físico"},
         {"k": "cabeza_cuello", "t": "largo", "l": "Cabeza y cuello", "ancho": 3, "filas": 2},
         {"k": "cardiovascular", "t": "largo", "l": "Cardiovascular", "ancho": 3, "filas": 2},
         {"k": "torax_mamas", "t": "largo", "l": "Tórax y mamas", "ancho": 3, "filas": 2},
         {"k": "respiratorio", "t": "largo", "l": "Respiratorio", "ancho": 3, "filas": 2},
         {"k": "abdomen", "t": "largo", "l": "Abdomen", "ancho": 3, "filas": 2},
         {"k": "genitourinario", "t": "largo", "l": "Aparato genitourinario", "ancho": 3, "filas": 2},
         {"k": "miembros_sup", "t": "largo", "l": "Miembros superiores", "ancho": 3, "filas": 2},
         {"k": "miembros_inf", "t": "largo", "l": "Miembros inferiores", "ancho": 3, "filas": 2},
         {"k": "nervioso", "t": "largo", "l": "Sistema nervioso", "ancho": 3, "filas": 2},
         {"k": "examenes", "t": "largo", "l": "Exámenes solicitados", "ancho": 3, "filas": 2},
         {"k": "impresion", "t": "largo", "l": "Impresión diagnóstica", "ancho": 3, "filas": 2},
         {"k": "tratamiento", "t": "largo", "l": "Tratamiento", "ancho": 3, "filas": 2},
     ]},
    {"k": "protocolo", "n": 6, "titulo": "Foja quirúrgica", "rol": CIRUJANO, "firma": "digital",
     "firma_texto": "Cirujano",
     "campos": [
         {"k": "cirujano", "t": "texto", "l": "Cirujano", "de": "equipo.cirujano", "ancho": 2},
         {"k": "fecha", "t": "fecha", "l": "Fecha", "de": "foja.fecha"},
         {"k": "ayudante", "t": "texto", "l": "1er ayudante", "de": "equipo.ayudante", "ancho": 2},
         {"k": "hora_comienzo", "t": "hora", "l": "Hora de comienzo", "de": "foja.hora"},
         {"k": "instrumentadora", "t": "texto", "l": "Instrumentadora", "de": "equipo.instrumentadora", "ancho": 2},
         {"k": "hora_termino", "t": "hora", "l": "Término"},
         {"k": "circular", "t": "texto", "l": "Circular", "de": "equipo.circulante", "ancho": 2},
         {"k": "anestesia", "t": "texto", "l": "Anestesia", "de": "foja.tipo_anestesia"},
         {"k": "procedimiento", "t": "texto", "l": "Procedimiento", "de": "foja.procedimiento", "ancho": 3},
         {"k": "descripcion", "t": "largo", "l": "Descripción de la cirugía", "ancho": 3, "filas": 14,
          "obligatorio": True},
     ]},
    {"k": "anestesia", "n": 7, "titulo": "Ficha anestésica", "rol": ANESTESISTA, "firma": "digital",
     "firma_texto": "Anestesiólogo", "junto": "protocolo",
     "campos": [
         {"k": "modificadores", "t": "multi", "l": "Modificadores", "op": MODIFICADORES, "ancho": 3},
         {"k": "procedimiento", "t": "texto", "l": "Diagnóstico / procedimiento quirúrgico",
          "de": "foja.procedimiento", "ancho": 3},
         {"k": "peso", "t": "numero", "l": "Peso (kg)", "de": "paciente.peso"},
         {"k": "asa", "t": "opcion", "l": "ASA", "op": ASA},
         {"k": "mallampati", "t": "opcion", "l": "Mallampati", "op": MALLAMPATI},
         {"k": "alergias", "t": "texto", "l": "Alergias", "ancho": 2},
         {"k": "ayuno", "t": "texto", "l": "Ayuno"},
         {"k": "evaluacion", "t": "largo", "l": "Evaluación preanestésica inmediata", "ancho": 3, "filas": 2},
         {"k": "med_preanestesica", "t": "tabla", "l": "Medicación preanestésica",
          "cols": [{"k": "droga", "l": "Droga", "t": "opcion", "op": MED_PREANESTESICA + ["Otra"]},
                   {"k": "dosis", "l": "Dosis", "t": "texto"}]},
         {"k": "tecnicas", "t": "multi", "l": "Técnicas anestésicas", "op": TECNICAS, "ancho": 3},
         {"k": "posicion", "t": "texto", "l": "Posición del paciente", "ancho": 3},
         {"k": "t_tiempos", "t": "titulo", "l": "Tiempos"},
         {"k": "inicio_anestesia", "t": "hora", "l": "Inicio de anestesia"},
         {"k": "inicio_cirugia", "t": "hora", "l": "Inicio de cirugía"},
         {"k": "fin_cirugia", "t": "hora", "l": "Fin de cirugía"},
         {"k": "fin_anestesia", "t": "hora", "l": "Fin de anestesia"},
         {"k": "signos", "t": "tabla", "l": "Signos vitales", "grafico": True,
          "cols": [{"k": "hora", "l": "Hora", "t": "hora"}, {"k": "tas", "l": "TAS", "t": "numero"},
                   {"k": "tad", "l": "TAD", "t": "numero"}, {"k": "fc", "l": "FC", "t": "numero"},
                   {"k": "sat", "l": "Sat O₂ %", "t": "numero"}, {"k": "co2", "l": "CO₂", "t": "numero"},
                   {"k": "temp", "l": "Temp. °C", "t": "numero"}, {"k": "diuresis", "l": "Diuresis ml", "t": "numero"}]},
         {"k": "drogas", "t": "tabla", "l": "Drogas",
          "cols": [{"k": "hora", "l": "Hora", "t": "hora"},
                   {"k": "droga", "l": "Droga", "t": "opcion", "op": DROGAS},
                   {"k": "dosis", "l": "Dosis", "t": "texto"}]},
         {"k": "monitoreo", "t": "multi", "l": "Monitorización", "op": MONITOREO, "ancho": 3},
         {"k": "recuperacion", "t": "largo", "l": "Recuperación / comentarios / indicaciones anestésicas postoperatorias",
          "ancho": 3, "filas": 3},
     ]},
    {"k": "preanestesica", "n": 8, "titulo": "Foja preanestésica", "rol": ANESTESISTA, "firma": "digital",
     "firma_texto": "Anestesiólogo",
     "campos": [
         {"k": "fecha", "t": "fecha", "l": "Fecha", "de": "hoy"},
         {"k": "peso", "t": "numero", "l": "Peso (kg)", "de": "paciente.peso"},
         {"k": "cirujano", "t": "texto", "l": "Cirujano", "de": "equipo.cirujano"},
         {"k": "cabecera", "t": "texto", "l": "Médico de cabecera / cardiólogo", "ancho": 2},
         {"k": "procedimiento", "t": "texto", "l": "Procedimiento quirúrgico programado", "de": "foja.procedimiento"},
         {"k": "motivo", "t": "largo", "l": "Motivo de la indicación quirúrgica", "ancho": 3, "filas": 2},
         {"k": "medicacion", "t": "multi", "l": "Medicación que recibe actualmente", "op": MEDICACION_ACTUAL, "ancho": 3},
         {"k": "medicacion_detalle", "t": "largo", "l": "Detalle de la medicación (cualquier vía, con o sin receta, "
                                                       "anticonceptivos, inhaladores, herbales, suplementos)",
          "ancho": 3, "filas": 2},
         {"k": "enfermedades", "t": "multi", "l": "Enfermedades actuales", "op": ENFERMEDADES, "ancho": 3},
         {"k": "enfermedades_detalle", "t": "largo", "l": "Detalle de enfermedades", "ancho": 3, "filas": 2},
         {"k": "alergias", "t": "largo", "l": "Alergias e intolerancias (reacciones que producen)", "ancho": 3,
          "filas": 2},
         {"k": "abuso", "t": "multi", "l": "Abuso de sustancias", "op": ["Alcohol", "Tabaquismo", "Drogas ilícitas"],
          "ancho": 3},
         {"k": "cirugias_previas", "t": "largo", "l": "Cirugías previas (fechas aproximadas)", "ancho": 3, "filas": 2},
         {"k": "experiencias", "t": "multi", "l": "Experiencias anestésicas previas (datos positivos)",
          "op": EXPERIENCIAS_ANESTESICAS, "ancho": 3},
         {"k": "t_examen", "t": "titulo", "l": "Examen físico (sólo datos positivos)"},
         {"k": "fc", "t": "texto", "l": "FC"},
         {"k": "ta", "t": "texto", "l": "TA"},
         {"k": "intubacion_dificil", "t": "si_no", "l": "Intubación dificultosa"},
         {"k": "mallampati", "t": "opcion", "l": "Mallampati", "op": MALLAMPATI},
         {"k": "dist_tm", "t": "texto", "l": "Distancia tiromentoniana"},
         {"k": "apertura_bucal", "t": "texto", "l": "Apertura bucal"},
         {"k": "gineco", "t": "multi", "l": "Embarazo / puerperio / lactancia",
          "op": ["Embarazo", "Puerperio", "Lactancia"]},
         {"k": "dentadura", "t": "multi", "l": "Dentadura", "op": ["Prótesis", "Faltantes", "Mal estado"]},
         {"k": "t_complementarios", "t": "titulo", "l": "Exámenes complementarios / interconsultas (sólo positivos)"},
         {"k": "cardiovascular", "t": "largo", "l": "Cardiovascular", "ancho": 3, "filas": 2},
         {"k": "laboratorio", "t": "largo", "l": "Laboratorio", "ancho": 3, "filas": 2},
         {"k": "t_previo", "t": "titulo", "l": "Previo al ingreso a quirófano"},
         {"k": "profilaxis_atb", "t": "si_no", "l": "Profilaxis antibiótica"},
         {"k": "profilaxis_antitetanica", "t": "si_no", "l": "Profilaxis antitetánica"},
         {"k": "heparina", "t": "si_no", "l": "Heparina profiláctica"},
         {"k": "avisos", "t": "largo", "l": "Avisos / detalles / otros a tener en cuenta", "ancho": 3, "filas": 2},
         {"k": "conclusion", "t": "largo", "l": "Conclusión, observaciones, sugerencias", "ancho": 3, "filas": 3},
     ]},
    {"k": "enfermeria", "n": 9, "titulo": "Hoja de enfermería", "rol": ENFERMERIA, "firma": "digital",
     "firma_texto": "Enfermería",
     "campos": [
         {"k": "fecha_ingreso", "t": "fecha", "l": "Fecha de ingreso", "de": "foja.fecha"},
         {"k": "hora_ingreso", "t": "hora", "l": "Hora", "de": "foja.hora"},
         {"k": "medico_cabecera", "t": "texto", "l": "Médico de cabecera"},
         {"k": "notas", "t": "tabla", "l": "Registro de enfermería",
          "cols": [{"k": "fecha", "l": "Fecha", "t": "fecha"}, {"k": "hora", "l": "Hora", "t": "hora"},
                   {"k": "nota", "l": "Control / procedimiento / observación", "t": "texto", "ancho": "large"}]},
     ]},
    {"k": "indicaciones", "n": 10, "titulo": "Indicaciones médicas", "rol": CIRUJANO, "firma": "digital",
     "firma_texto": "Médico · servicio responsable",
     "campos": [
         {"k": "diagnostico", "t": "texto", "l": "Diagnóstico", "ancho": 3},
         {"k": "servicio", "t": "texto", "l": "Servicio", "def": "Quirófano"},
         {"k": "fecha_ingreso", "t": "fecha", "l": "Fecha de ingreso", "de": "foja.fecha"},
         {"k": "cama", "t": "texto", "l": "Cama N°"},
         {"k": "sala", "t": "texto", "l": "Sala / piso", "de": "foja.sala"},
         {"k": "resumen", "t": "largo", "l": "Resumen clínico y plan a seguir", "ancho": 3, "filas": 3},
         {"k": "t_signos", "t": "titulo", "l": "Signos vitales"},
         {"k": "peso", "t": "numero", "l": "Peso (kg)", "de": "paciente.peso"},
         {"k": "talla", "t": "numero", "l": "Talla (cm)", "de": "paciente.talla"},
         {"k": "ta", "t": "texto", "l": "T.A."},
         {"k": "fc", "t": "texto", "l": "F.C."},
         {"k": "fr", "t": "texto", "l": "F.R."},
         {"k": "pulso", "t": "texto", "l": "Pulso"},
         {"k": "temp", "t": "texto", "l": "Temp."},
         {"k": "otro_signo", "t": "texto", "l": "Otro", "ancho": 2},
         {"k": "indicaciones", "t": "tabla", "l": "Indicaciones médicas",
          "cols": [{"k": "fecha", "l": "Fecha", "t": "fecha"}, {"k": "hora", "l": "Hora", "t": "hora"},
                   {"k": "indicacion", "l": "Indicación", "t": "texto", "ancho": "large"}]},
         {"k": "laboratorio", "t": "largo", "l": "Exámenes de laboratorio y/o auxiliares de diagnóstico", "ancho": 3,
          "filas": 2},
         {"k": "pronostico", "t": "largo", "l": "Pronóstico", "ancho": 3, "filas": 2},
         {"k": "tratamiento", "t": "largo", "l": "Tratamiento a seguir", "ancho": 3, "filas": 2},
     ]},
    {"k": "checklist", "n": 11, "titulo": "Listado de verificación de la seguridad de la cirugía", "rol": CIRCULANTE,
     "firma": "digital", "firma_texto": "Responsable",
     "campos": [
         {"k": "procedimiento", "t": "texto", "l": "Procedimiento", "de": "foja.procedimiento", "ancho": 3},
         {"k": "verificacion", "t": "checks", "l": "Verificación"},
         {"k": "observaciones", "t": "largo", "l": "Observaciones", "ancho": 3, "filas": 2},
     ]},
]
POR_CLAVE = {h["k"]: h for h in HOJAS}
ORDEN = [h["k"] for h in HOJAS]
FIRMA_DIGITAL = [h["k"] for h in HOJAS if h["firma"] == "digital"]
FIRMA_PAPEL = [h["k"] for h in HOJAS if h["firma"] == "papel"]
CON_DATOS = [h["k"] for h in HOJAS if h["campos"]]


def hoja(k: str) -> dict[str, Any]:
    return POR_CLAVE[k]


def campos_que_guardan(h: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in h["campos"] if c["t"] != "titulo"]


def items_checklist() -> list[tuple[str, str, str, str]]:
    """[(clave, momento, grupo, ítem)] en orden. La clave es estable: momento-número."""
    out = []
    for mk, mt, grupos in CHECKLIST:
        i = 0
        for g, items in grupos:
            for it in items:
                i += 1
                out.append((f"{mk}-{i:02d}", mt, g, it))
    return out
