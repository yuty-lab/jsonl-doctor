# jsonl-doctor

**Una puerta de CI de solo lectura para datos de entrenamiento y evaluación de LLM.**

[English](README.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)](pyproject.toml)

jsonl-doctor comprueba los conjuntos de datos JSON Lines antes de que entren en una canalización de entrenamiento o evaluación: validez línea a línea, conformidad con un esquema (con inferencia automática de la especificación), duplicados exactos y casi duplicados, contaminación de benchmarks y secretos con forma de credencial — todo ello resumido en un único veredicto de puerta PASS / WARN / FAIL con códigos de salida aptos para CI.

Tres propiedades definen la herramienta:

- **Cero dependencias.** Solo la biblioteca estándar de Python. No hay nada que instalar con pip ni ningún entorno que construir: copias el directorio y lo ejecutas.
- **Estrictamente de solo lectura.** La herramienta nunca modifica, corrige ni reescribe tus datos. Emite veredictos y evidencias; lo que hagas con ellos es asunto de tu canalización.
- **Una puerta, con recibo.** La inferencia de esquemas y un manifiesto reproducible y legible por máquina (hash del archivo calculado *durante* el escaneo, huella de la especificación, huella de la política efectiva) se integran en la misma puerta, de modo que una ejecución aprobada puede volver a verificarse después, byte a byte.

## De rojo a verde en treinta segundos

Un archivo de entrenamiento que contiene accidentalmente elementos de evaluación:

```console
$ ./jsonl-doctor contaminate examples/train.jsonl --benchmark examples/eval.jsonl --train-field question --eval-field question
Dataset: examples/train.jsonl (3 records, 0 skipped)
Benchmarks: examples/eval.jsonl (3 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 1
  dataset line 1 ~ examples/eval.jsonl line 1: similarity 1.00
Normalized matches: 0
Fragment matches: 1
  dataset line 2 ~ examples/eval.jsonl line 2: coverage 0.91
Near matches (warning only): 0
Contaminated dataset lines: 2  Warning-only lines: 0
Verdict: FAIL
```

Elimina los registros contaminados y el mismo comando pasa a verde:

```console
$ ./jsonl-doctor contaminate examples/train-clean.jsonl --benchmark examples/eval.jsonl --train-field question --eval-field question
Dataset: examples/train-clean.jsonl (2 records, 0 skipped)
Benchmarks: examples/eval.jsonl (3 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 0
Normalized matches: 0
Fragment matches: 0
Near matches (warning only): 0
Contaminated dataset lines: 0  Warning-only lines: 0
Verdict: PASS
```

## Tabla de contenidos

- [El problema](#el-problema)
- [Funciones](#funciones)
- [Instalación](#instalación)
- [Uso](#uso)
  - [check — ¿es cada línea JSON válido?](#check--es-cada-línea-json-válido)
  - [schema — ¿cumplen los registros la especificación?](#schema--cumplen-los-registros-la-especificación)
  - [schema --infer — genera la especificación desde los datos](#schema---infer--genera-la-especificación-desde-los-datos)
  - [dupes — duplicados exactos y casi duplicados](#dupes--duplicados-exactos-y-casi-duplicados)
  - [contaminate — ¿está el benchmark dentro de tus datos de entrenamiento?](#contaminate--está-el-benchmark-dentro-de-tus-datos-de-entrenamiento)
  - [secrets — formas de credencial](#secrets--formas-de-credencial)
  - [stats — visión estructural](#stats--visión-estructural)
  - [report — la puerta de una pasada, con manifiesto](#report--la-puerta-de-una-pasada-con-manifiesto)
- [Comparación con otras herramientas](#comparación-con-otras-herramientas)
- [Perfil de memoria](#perfil-de-memoria)
- [Cómo funciona](#cómo-funciona)
- [Códigos de salida](#códigos-de-salida)
- [Limitaciones](#limitaciones)
- [Hoja de ruta](#hoja-de-ruta)
- [Contribuir](#contribuir)
- [Licencia](#licencia)

## El problema

JSON Lines (`.jsonl`) es el formato de facto para conjuntos de ajuste fino de LLM, benchmarks de evaluación y registros de prompts/respuestas. También es frágil de maneras que permanecen invisibles hasta que hacen daño:

- Una línea truncada o una llave que falta hace que un cargador falle — o, peor, que descarte registros en silencio.
- Los campos derivan con el tiempo: un productor empieza a emitir `id` como cadena, o un campo obligatorio desaparece discretamente de algunos registros.
- Los ejemplos duplicados y casi duplicados se filtran entre las divisiones de entrenamiento y de prueba e inflan las puntuaciones de evaluación.
- Los elementos del benchmark acaban dentro de los datos de entrenamiento — a veces copiados literalmente, a veces ligeramente reescritos, a veces incrustados enteros dentro de muestras más largas.
- Las credenciales se confirman en los conjuntos de datos y se quedan allí.

Las herramientas JSON genéricas validan la *sintaxis*. jsonl-doctor valida el *conjunto de datos*, y lo hace sin tocar nunca los datos.

## Funciones

| Comando | Qué hace |
| --- | --- |
| `check` | Analiza cada línea como JSON; informa de las líneas incorrectas con número de línea y mensajes del analizador, además de los conteos total / en blanco / válidas / incorrectas. |
| `schema` | Valida los registros contra una pequeña especificación JSON (campos obligatorios + tipos por campo); informa de cada infracción con su número de línea. |
| `schema --infer` | **Genera** una especificación desde los propios datos: nombres de campo, tipos resueltos, campos obligatorios y tasas de aparición por campo. Devuélvela a `schema` para fijar el estándar. |
| `dupes` | Encuentra duplicados exactos (insensible al orden de claves) y casi duplicados mediante huellas SimHash de 64 bits con generación de candidatos por bandas. `--field` toma la huella de un solo campo de texto (admite rutas como `messages[*].content`); `--tokenize` selecciona tokenización por palabras / bigramas de caracteres / automática. |
| `contaminate` | Compara un conjunto de datos con archivos de benchmark en cuatro capas de evidencia — exacta sin procesar, exacta normalizada, fragmento (cobertura de n-gramas de caracteres) y cercanía SimHash — con rutas de campo por lado, evidencia de números de línea por par, y fallo duro en las tres primeras capas. |
| `secrets` | Escanea solo formas de credencial de alta confianza (encabezados de clave privada, ID de clave de acceso de AWS, tokens de GitHub, claves estilo OpenAI, asignaciones `api_key = ...`). Informa de la regla, la línea y el campo — nunca del valor. |
| `stats` | Informa del tamaño del archivo, los conteos de líneas, la frecuencia de campos de nivel superior y la distribución de longitudes de línea (mínimo / máximo / media). |
| `report` | Ejecuta check + schema + dupes + stats en **una sola pasada en streaming** y termina con veredictos PASS / WARN / FAIL por sección y en general. `--manifest` escribe además un recibo JSON reproducible. |

Todos los comandos admiten salida legible por máquina con `--json` y usan los códigos de salida unificados descritos en [Códigos de salida](#códigos-de-salida).

## Instalación

Sin dependencias de terceros — solo la biblioteca estándar de Python 3.9+.

```bash
# Opción 1: ejecutar directamente desde un clon
git clone https://github.com/jsonl-doctor/jsonl-doctor.git
cd jsonl-doctor
./jsonl-doctor --help

# Opción 2: punto de entrada como módulo, lo mismo
python3 -m jsonl_doctor --help

# Opción 3: instalar el script de consola
pip install .
jsonl-doctor --help
```

## Uso

Los ejemplos siguientes se ejecutan contra los archivos de `examples/` y `tests/fixtures/`. Toda la salida mostrada es salida real del programa.

### check — ¿es cada línea JSON válido?

```console
$ ./jsonl-doctor check examples/sample.jsonl
File: examples/sample.jsonl
Total lines: 11  Blank: 1  Valid: 8  Bad: 2
  line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: Unterminated string starting at: line 1 column 19 (char 18)
Result: FAIL
```

### schema — ¿cumplen los registros la especificación?

Una especificación es un pequeño archivo JSON (`examples/schema.json`):

```json
{"required": ["id", "text", "label"],
 "types": {"id": "int", "text": "str", "label": "str"}}
```

```console
$ ./jsonl-doctor schema examples/sample.jsonl --spec examples/schema.json
File: examples/sample.jsonl
Records checked: 8  Skipped (non-object): 0
Violations: 4
  line 6: invalid JSON: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: invalid JSON: Unterminated string starting at: line 1 column 19 (char 18)
  line 8, field 'text': missing required field
  line 9, field 'id': expected int, got str
Result: FAIL
```

Nombres de tipo admitidos: `str`, `int`, `float`, `number`, `bool`, `list`, `dict`, `null`, `any`. (Los booleanos JSON nunca se aceptan como `int`.)

### schema --infer — genera la especificación desde los datos

¿Aún no tienes especificación? Infiérela. La salida es una especificación lista para usar, más estadísticas por campo:

```console
$ ./jsonl-doctor schema examples/sample.jsonl --infer
{
  "required": [
    "id",
    "label"
  ],
  "types": {
    "id": "any",
    "text": "str",
    "label": "str"
  },
  "field_stats": {
    "id": {
      "type": "any",
      "present_in": 8,
      "occurrence_rate": 1.0
    },
    "text": {
      "type": "str",
      "present_in": 7,
      "occurrence_rate": 0.875
    },
    "label": {
      "type": "str",
      "present_in": 8,
      "occurrence_rate": 1.0
    }
  },
  "records_seen": 8
}
```

Observa cómo la inferencia saca a la luz honestamente los problemas de los propios datos: `id` se resuelve como `any` porque un registro lleva un id de cadena, y `text` tiene una tasa de aparición de 0.875 porque a un registro le falta. Guarda la especificación inferida con `--out spec.json`, revísala y úsala después con `schema --spec spec.json` para someter los datos futuros a ese estándar.

### dupes — duplicados exactos y casi duplicados

```console
$ ./jsonl-doctor dupes examples/sample.jsonl
File: examples/sample.jsonl
Records scanned: 10
Exact duplicate groups: 1
  lines 2, 5 (2 copies)
Near-duplicate pairs: 3
  lines 1 & 4: similarity 0.95
  lines 2 & 11: similarity 0.91
  lines 5 & 11: similarity 0.91
Result: FAIL
```

Los duplicados exactos se comparan sobre JSON canonizado, así que el orden de claves no los oculta. Los casi duplicados usan SimHash (véase [Cómo funciona](#cómo-funciona)); ajusta la sensibilidad con `--threshold` (por defecto `0.9`).

Toma la huella de un solo campo en lugar de todo el registro — dos registros que solo difieren en un `id` se reconocen entonces como duplicados del texto que contienen:

```console
$ ./jsonl-doctor dupes examples/sample.jsonl --field text
File: examples/sample.jsonl
Field: text (fingerprinting this field's text only)
Records scanned: 7
Skipped lines: 3 (field missing or not a string)
Exact duplicate groups: 2
  lines 1, 4 (2 copies)
  lines 2, 5 (2 copies)
Near-duplicate pairs: 0
Result: FAIL
```

`--field` acepta rutas de campo, de modo que `messages[*].content` toma la huella del contenido de cada mensaje. Las líneas en las que la ruta no produce ninguna cadena se omiten y se cuentan, nunca se tratan en silencio como comprobadas.

La tokenización es automática: el texto cuyos caracteres son en su mayoría CJK se huella con bigramas de caracteres en lugar de tokens de palabras, de modo que los registros en chino o japonés se comparan de forma significativa:

```console
$ ./jsonl-doctor dupes tests/fixtures/cjk-emoji.jsonl --threshold 0.8
File: tests/fixtures/cjk-emoji.jsonl
Records scanned: 3
Exact duplicate groups: 0
Near-duplicate pairs: 1
  lines 1 & 2: similarity 0.86
Result: FAIL
```

Sustitúyela con `--tokenize word|char|auto` cuando necesites fijar el comportamiento.

### contaminate — ¿está el benchmark dentro de tus datos de entrenamiento?

`contaminate` compara un conjunto de datos con uno o más archivos de benchmark e informa de la evidencia en cuatro capas separadas:

1. **Exact (exacta)** — el texto comparado es idéntico byte a byte (con rutas de campo: la cadena extraída; sin ellas: la línea sin procesar).
2. **Normalized (normalizada)** — idéntico tras la normalización: plegado de mayúsculas/minúsculas Unicode, eliminación de puntuación, colapso de espacios en blanco (sin rutas de campo: tras la canonización JSON, de modo que las diferencias de orden de claves y espaciado caen en esta capa).
3. **Fragment (fragmento)** — cobertura de n-gramas de caracteres: al menos `--fragment-threshold` (por defecto 0.8) de los n-gramas de caracteres `--ngram` (por defecto 8) del texto del benchmark aparecen en el texto del conjunto de datos. Esta capa existe para un solo trabajo: atrapar un elemento de benchmark corto incrustado entero dentro de una muestra de entrenamiento mucho más larga, donde la similitud del texto completo se diluye por debajo de cualquier umbral sensato. Los textos de benchmark más cortos que `--min-fragment` caracteres (por defecto 24) no son juzgados por esta capa.
4. **Near (cercana)** — similitud SimHash igual o superior a `--threshold` (por defecto 0.9). Las coincidencias cercanas son **solo advertencias**; añade `--strict` para que también hagan fallar la puerta. Las capas 1–3 son evidencia dura y hacen fallar la puerta por sí solas.

Ambos lados aceptan rutas de campo (`--train-field`, `--eval-field`), incluidos comodines de lista como `messages[*].content`. Los registros en los que la ruta no produce ninguna cadena se omiten y se cuentan en ambos lados.

Los fixtures de aceptación de `tests/fixtures/` (archivo de entrenamiento comparado con el archivo de evaluación, ambos por el campo `question`) muestran exactamente qué atrapa cada capa y qué no:

| Caso | Líneas | Resultado |
| --- | --- | --- |
| Copia literal de un elemento del benchmark | dataset 1 ~ eval 1 | **exact**, similitud 1.00 |
| Edición ligera (una palabra cambiada) | dataset 2 ~ eval 2 | **fragment** cobertura 0.93, y **near** similitud 0.92 |
| Elemento del benchmark incrustado entero en un pasaje largo de entrenamiento | dataset 5 ~ eval 5 | **fragment** cobertura 1.00; la capa near *no* se activa — la similitud del texto completo queda diluida por el texto circundante |
| Reescritura profunda (la misma pregunta, reformulada como afirmación con palabras en su mayoría distintas) | dataset 3 frente a eval 3 | **no atrapado** por ninguna capa — una limitación documentada, no un vacío silencioso |
| La misma plantilla de instrucción, contenido no relacionado | dataset 4 frente a eval 4 | correctamente **no marcado** (la plantilla compartida es una fracción pequeña del texto, así que la cobertura se mantiene baja) |
| Registro no relacionado | dataset 6 | no marcado |

```console
$ ./jsonl-doctor contaminate tests/fixtures/contam-train.jsonl --benchmark tests/fixtures/contam-eval.jsonl --train-field question --eval-field question
Dataset: tests/fixtures/contam-train.jsonl (6 records, 0 skipped)
Benchmarks: tests/fixtures/contam-eval.jsonl (5 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 1
  dataset line 1 ~ tests/fixtures/contam-eval.jsonl line 1: similarity 1.00
Normalized matches: 0
Fragment matches: 2
  dataset line 2 ~ tests/fixtures/contam-eval.jsonl line 2: coverage 0.93
  dataset line 5 ~ tests/fixtures/contam-eval.jsonl line 5: coverage 1.00
Near matches (warning only): 1
  dataset line 2 ~ tests/fixtures/contam-eval.jsonl line 2: similarity 0.92
Contaminated dataset lines: 3  Warning-only lines: 0
Verdict: FAIL
```

Si alguna entrada no puede leerse hasta el final, o un conjunto de candidatos supera su límite de seguridad, el veredicto es `INCOMPLETE` y el código de salida es 2 — un escaneo sin terminar nunca se informa como «no se encontró contaminación».

### secrets — formas de credencial

```console
$ ./jsonl-doctor secrets examples/secrets.jsonl
File: examples/secrets.jsonl
Lines scanned: 7
Findings: 5
  aws_access_key: 1
  generic_credential_assignment: 1
  github_token: 1
  openai_key: 1
  private_key_header: 1
  line 2, field 'config': openai_key
  line 3, field 'note': aws_access_key
  line 4, field 'token': github_token
  line 5, field 'key_material': private_key_header
  line 6, field 'db': generic_credential_assignment
Result: FAIL
```

El alcance es deliberadamente estrecho — solo formas de credencial que pueden reconocerse con alta confianza:

- encabezados de clave privada (`-----BEGIN ... PRIVATE KEY-----`),
- ID de clave de acceso de AWS (`AKIA...` / `ASIA...`),
- tokens de GitHub (`ghp_...`, `github_pat_...`, …),
- claves estilo OpenAI (`sk-...`, `sk-proj-...`),
- asignaciones genéricas (`api_key = ...`, `password: ...`, …).

Los informes contienen el nombre de la regla, el número de línea, el campo de nivel superior y los conteos — **nunca el valor coincidente, ni siquiera enmascarado** — de modo que un informe puede pegarse en un gestor de incidencias con seguridad. Esto es un escáner de patrones, no un motor de PII: las direcciones de correo electrónico, los números de teléfono, los IBAN y los números de tarjeta *no* se escanean (véase [Hoja de ruta](#hoja-de-ruta)), y un resultado limpio significa solo «no se encontró ninguna de estas formas de credencial», nunca «este archivo no contiene nada sensible».

### stats — visión estructural

```console
$ ./jsonl-doctor stats examples/sample.jsonl
File: examples/sample.jsonl
Size: 1138 bytes
Lines: 11 total, 1 blank, 8 parsed, 2 bad
Field frequency (top-level keys):
  id: 8
  label: 8
  text: 7
Line length (chars): min 32, max 158, avg 112.7
Result: FAIL
```

### report — la puerta de una pasada, con manifiesto

Un comando, una pasada en streaming, un veredicto al final:

```console
$ ./jsonl-doctor report examples/sample.jsonl --spec examples/schema.json
File: examples/sample.jsonl  (1138 bytes)
[check]  11 lines: 8 valid, 2 bad, 1 blank
           line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
           line 7: Unterminated string starting at: line 1 column 19 (char 18)
[schema] 8 records checked, 4 violations
           line 6: invalid JSON: Expecting ',' delimiter: line 1 column 78 (char 77)
           line 7: Unterminated string starting at: line 1 column 19 (char 18)
           line 8, field 'text': missing required field
           line 9, field 'id': expected int, got str
[dupes]  10 records: 1 exact groups, 3 near-duplicate pairs
           exact: lines 2, 5 (2 copies)
           near: lines 1 & 4, similarity 0.95
           near: lines 2 & 11, similarity 0.91
           near: lines 5 & 11, similarity 0.91
[stats]  fields: id x8, label x8, text x7
           line length (chars): min 32, max 158, avg 112.7
Verdict:
  check   FAIL
  schema  FAIL
  dupes   FAIL
  stats   PASS
  OVERALL FAIL
```

Reglas del veredicto: las líneas incorrectas, las infracciones de esquema o los duplicados exactos producen **FAIL**; los casi duplicados por sí solos producen **WARN**; en caso contrario, **PASS**. El código de salida sigue al veredicto (FAIL → 1; añade `--strict` para que WARN también haga fallar la ejecución). `--spec` es opcional — sin ella, la sección de esquema informa SKIPPED.

Añade `--manifest FILE` para escribir también un recibo legible por máquina. El hash del archivo se acumula **durante** el escaneo, sobre los bytes que el escaneo leyó realmente — el archivo no se vuelve a abrir después:

```json
{
  "manifest_version": 1,
  "tool": "jsonl-doctor",
  "tool_version": "0.2.0",
  "generated_at": "2026-12-06T17:00:54Z",
  "file": {
    "path": "examples/sample.jsonl",
    "sha256": "86844cdbcf669b23e1c48ec0769c8a9c3e90abf6ea2e87515f6a09c0e14e1eb3",
    "bytes": 1138
  },
  "spec": {
    "path": "examples/schema.json",
    "sha256": "6a9535e4edfc8afd85cfd76adbd31a91c6278b1dfa95bd03026b6cdb60efe168"
  },
  "policy": {
    "command": "report",
    "threshold": 0.9,
    "tokenize": "auto",
    "strict": false,
    "spec_sha256": "6a9535e4edfc8afd85cfd76adbd31a91c6278b1dfa95bd03026b6cdb60efe168"
  },
  "policy_sha256": "e052ae0e43b8619f2a9665a58c2d9c07f86fd5326af2be537f8ff8dafa3be06e",
  "counts": {
    "total_lines": 11,
    "valid_lines": 8,
    "bad_lines": 2,
    "records": 10,
    "schema_violations": 4
  },
  "sections": {
    "check": "FAIL",
    "schema": "FAIL",
    "dupes": "FAIL",
    "stats": "PASS"
  },
  "verdict": "FAIL",
  "complete": true
}
```

Reproducibilidad, verificada: ejecutar el mismo comando dos veces sobre la misma entrada produce el mismo `file.sha256`, los mismos veredictos y el mismo `policy_sha256` (solo difiere `generated_at`); cambiar un solo byte de la entrada cambia `file.sha256`. La transcripción completa de esta comprobación se distribuye con la evidencia de pruebas del proyecto.

## Comparación con otras herramientas

A fecha de diciembre de 2026, dicho tan llanamente como podemos — esta herramienta hace *menos* que los marcos siguientes, a propósito:

| Herramienta | Qué es | En qué se diferencia jsonl-doctor |
| --- | --- | --- |
| **datasets-lint** | El competidor ligero más cercano — «ruff para datos de entrenamiento»: casi duplicados MinHash/LSH, contaminación, PII, comprobaciones de esquema, códigos de salida 0/1/2, salida SARIF, una GitHub Action. | Requiere una instalación con pip y dependencias, e incluye un modo `--fix` que reescribe tus datos. jsonl-doctor tiene cero dependencias (copias el directorio y lo ejecutas) y es estrictamente de solo lectura: emite veredictos, nunca edita el conjunto de datos. |
| **jq** | Un lenguaje de consulta y transformación de JSON; `jq empty` sirve también como comprobación de sintaxis. | jq responde a «¿se puede analizar?». No tiene inferencia de esquemas, deduplicación, comprobaciones de contaminación ni de credenciales, ni veredicto a nivel de conjunto de datos. |
| **jsonlkit** | Una CLI de Node para JSONL: validación contra 7 formatos de ajuste fino, un comando fix, deduplicación exacta (SHA-1 del registro completo o por clave), stats. | Su deduplicación no tiene capa de casi duplicados; la inferencia de esquemas figura en su sitio como «Planned for v0.2», aún no publicada; sin escaneo de contaminación ni de credenciales; las comprobaciones se ejecutan como comandos separados, sin veredicto de puerta combinado ni manifiesto. |
| **Data-Juicer** | El marco de procesamiento de datos de Alibaba: más de 200 operadores compuestos mediante recetas YAML, que produce conjuntos de datos transformados, hasta clústeres Ray. | Es un marco de procesamiento, no una puerta de solo lectura. Su filtro de contaminación (añadido en v1.6.3, 2026-11-24) *elimina* filas en lugar de informar de la evidencia por pares, y la pila de dependencias es pesada para comprobar un solo archivo. |
| **Presidio** | El motor de detección y redacción de PII de Microsoft — un SDK para integrar en tu propio código, con modelos NER vía spaCy/transformers. | Una biblioteca de integración, no una puerta de archivo independiente y de solo lectura: escribes y alojas el código que la ejecuta. El escaneo de credenciales de jsonl-doctor es solo por patrones y mucho más estrecho — y se ejecuta en cualquier lugar donde esté Python, sin nada que instalar. |
| **Great Expectations / Pandera** | Marcos de calidad de datos de escala organizativa para DataFrames y SQL: conjuntos de expectativas, puntos de control, documentación generada. | Validan tablas, no flujos de registros JSONL, y necesitan montaje y configuración del proyecto. jsonl-doctor es un comando contra un archivo, con comprobaciones específicas de datos de LLM (casi duplicados, contaminación, credenciales) que ellos no ofrecen. |

La cuña, dicha honestamente: si necesitas datos *procesados*, usa un marco. Si necesitas un archivo *juzgado* — en CI, en un portátil, en una sala sin conexión a la red, sin paso de instalación y con un recibo que puedes volver a verificar después — ese es el trabajo para el que está construida esta herramienta.

## Perfil de memoria

Sin afirmaciones genéricas: el comportamiento de memoria difiere por comprobación.

| Comprobación | Qué se mantiene en memoria |
| --- | --- |
| `check`, `schema`, `secrets` | Una línea cada vez, más contadores y la lista de hallazgos. Prácticamente constante respecto al tamaño del archivo. |
| `stats` | Una línea cada vez, más un entero por línea (conservado para la distribución de longitudes) y el contador de campos. Crece lentamente con el número de líneas. |
| `dupes`, `report` | El índice de deduplicación: un hash de la forma canónica y una huella de 64 bits por registro, más los cubos de bandas. Crece linealmente con el **número de registros** (una pequeña constante por registro), no con el tamaño del archivo en bytes. |
| `contaminate` | Las huellas de unidad de ambos lados, más un índice invertido de n-gramas de caracteres sobre el lado del benchmark. Crece con el número de textos comparados. |

Dos límites se aplican en todas partes: las líneas completas se leen en memoria de una en una, de modo que una línea de N bytes cuesta aproximadamente N bytes mientras se procesa (no se impone un límite por línea); y los conjuntos de candidatos tienen topes duros — superar uno marca el escaneo como `INCOMPLETE` (código de salida 2) en lugar de truncar la evidencia en silencio.

## Cómo funciona

**Detección de casi duplicados con SimHash.** El texto de cada registro se tokeniza (tokens de palabras, o bigramas de caracteres para texto de mayoría CJK en modo `auto`). Cada token se somete a hash de 64 bits con MD5 — deliberadamente *no* con el `hash()` integrado de Python, cuya sal aleatoria por proceso haría que las huellas difirieran entre ejecuciones; la estabilidad de la salida frente a valores de `PYTHONHASHSEED` está verificada por la suite de pruebas. Para cada posición de bit, los tokens votan +peso / −peso según su bit de hash (los pesos son las frecuencias de los tokens); el signo de cada uno de los 64 acumuladores se convierte en un bit de la huella del registro (el SimHash de Charikar). La similitud es `1 − distancia_hamming / 64`.

**Generación de candidatos por bandas.** Comparar todos los pares es O(n²). La huella se divide en al menos *k+1* bandas, donde *k* es la distancia de Hamming máxima que permite el umbral: dos huellas a distancia *k* como máximo difieren en como máximo *k* bandas, así que al menos una banda es idéntica — por tanto, las bandas devuelven un superconjunto garantizado de los pares que aceptaría un escaneo por fuerza bruta, y cada candidato se verifica después con la similitud exacta. Las bandas cambian el coste, nunca el resultado; la suite de pruebas afirma la equivalencia frente a la fuerza bruta en muestras pequeñas.

**Inferencia de esquemas.** Una pasada registra, para cada campo de nivel superior, en cuántos registros objeto aparece y qué tipos JSON toman sus valores. Un campo presente en todos los registros se convierte en `required`; un campo cuyos valores son solo `int` y `float` se resuelve como `number`; un campo con tipos heterogéneos se resuelve como `any`.

**Capas de contaminación.** La coincidencia exacta y la exacta normalizada son búsquedas por hash sobre los textos comparados. La capa de fragmento construye un índice invertido de los n-gramas de caracteres de los textos del benchmark (sobre texto normalizado) e informa, por par, de la proporción de n-gramas del texto del benchmark que aparecen en el texto del conjunto de datos — una cifra de cobertura, no una puntuación de similitud. La capa cercana reutiliza la maquinaria de bandas SimHash entre los dos archivos.

**Escaneo de credenciales.** Cinco familias de reglas (véase [secrets](#secrets--formas-de-credencial)) aplicadas por línea. Las coincidencias se atribuyen a un campo de nivel superior cuando la línea se analiza como objeto JSON. Los valores coincidentes se usan solo para la atribución y la supresión de solapamientos dentro del proceso y nunca se almacenan en el resultado.

**Manifiesto.** Durante el escaneo de `report`, un SHA-256 se actualiza con los bytes sin procesar de cada línea a medida que se lee; el manifiesto lleva ese hash, el conteo de bytes realmente leídos, el SHA-256 del archivo de especificación (calculado sobre los bytes leídos al cargar la especificación), una huella SHA-256 de la política efectiva (umbral, tokenización, rigor, huella de la especificación), las versiones de la herramienta y del manifiesto, los veredictos por sección y una marca `complete`.

## Códigos de salida

Un esquema para todos los comandos:

| Código | Significado |
| --- | --- |
| 0 | El escaneo se completó y aprobó. (`report` / `contaminate`: veredicto PASS, o WARN sin `--strict`.) |
| 1 | La puerta falló: se encontraron problemas (líneas incorrectas, infracciones, duplicados, evidencia de contaminación, formas de credencial). |
| 2 | Error de uso, configuración o E/S — **o el escaneo no se completó**. Un escaneo incompleto nunca sale con 0 ni con 1. Un campo indicado (`contaminate --train-field` / `--eval-field`, `dupes --field`) que no produce ningún valor utilizable en un lado también cuenta como incompleto: un nombre de campo mal escrito se informa, nunca se pasa por alto en silencio. |

## Limitaciones

Dichas llanamente, con la evidencia donde la tenemos:

- **Las reescrituras profundas escapan a la detección de contaminación.** Un elemento del benchmark reformulado con palabras en su mayoría distintas no lo atrapa ninguna capa (el grupo 3 de fixtures en `tests/fixtures/` lo demuestra). Atraparlos necesitaría embeddings o juicio de un modelo, lo que rompería la regla de cero dependencias; elegimos la regla.
- **La capa cercana es probabilística.** La similitud SimHash cerca del umbral es aproximada; los pares en el límite pueden cambiar de lado cuando el umbral se mueve. La evidencia exacta, normalizada y de fragmento es determinista.
- **La capa de fragmento ignora los textos de benchmark muy cortos** (por debajo de `--min-fragment` caracteres, por defecto 24): no hay texto suficiente para que la cobertura signifique algo.
- **El escaneo de credenciales es solo por patrones.** Los secretos ofuscados, divididos o codificados son invisibles para él; los formatos de clave nuevos se escapan hasta que existe una regla; y la PII general (correos electrónicos, números de teléfono, IBAN, números de tarjeta) está por completo fuera del alcance.
- **Claves JSON duplicadas:** el analizador conserva el último valor (comportamiento estándar de `json.loads`), y cada comprobación ve ese valor. El valor anterior no se informa.
- **Las líneas que no son objetos** (arrays, escalares) son JSON válido para `check`, cuentan como infracciones para `schema`, la inferencia de esquemas las ignora, y `dupes` y `contaminate` las comparan como texto sin procesar/canonizado.
- **Los archivos se decodifican como UTF-8.** Se tolera una marca de orden de bytes; otras codificaciones fallan ruidosamente (código de salida 2) en lugar de ser adivinadas.
- **Cada línea se mantiene entera en memoria de una en una** (véase [Perfil de memoria](#perfil-de-memoria)); no hay límite de tamaño por línea.

## Hoja de ruta

- ~~Generación de candidatos por bandas (estilo LSH) para casi duplicados~~ — publicado en 0.2.0.
- ~~Comprobación de contaminación de benchmarks~~ — publicado en 0.2.0.
- ~~Escaneo de formas de credencial~~ — publicado en 0.2.0 (alcance estrecho, véase [secrets](#secrets--formas-de-credencial)).
- ~~Manifiesto de ejecución legible por máquina~~ — publicado en 0.2.0.
- Detección de casi duplicados entre archivos para el comando `dupes` (hoy compara dentro de un solo archivo; `contaminate` cubre el caso entre archivos para benchmarks).
- Estimaciones aproximadas de presupuesto de tokens en `stats` (aproximaciones por campo basadas en caracteres/palabras, claramente etiquetadas como estimaciones).
- Lectura desde la entrada estándar (`-`) para su uso en tuberías de shell.
- Detección general de PII (correos electrónicos, números de teléfono, IBAN, números de tarjeta): deliberadamente **no** está hoy en el comando `secrets` — la detección solo por patrones allí produce una falsa confianza; solo llegará con validación por suma de comprobación y una historia honesta de precisión.
- Restricciones adicionales en los archivos de especificación (patrones de cadena, rangos numéricos).

## Contribuir

Véase [CONTRIBUTING.md](CONTRIBUTING.md). La suite de pruebas se ejecuta solo con la biblioteca estándar:

```bash
python3 -m unittest discover -s tests -v
```

## Licencia

MIT — véase [LICENSE](LICENSE).
