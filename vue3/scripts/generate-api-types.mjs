// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

/**
 * Generador nativo offline de tipos OpenAPI -> TypeScript para RoSGrid (`src/types/openapi.generated.ts`).
 *
 * Modos soportados sin dependencias externas (compatible con `--frozen-lockfile` y `--network none`):
 * 1. `--input <ruta.json>` o variable `OPENAPI_SCHEMA_PATH` / `./openapi.json`: convierte esquemas OpenAPI 3.x.
 * 2. Fallback monorepo (`../fastapi/src/api/v1/*.py` + `../fastapi/src/schemas/*.py`): extrae rutas FastAPI
 *    y modelos Pydantic directamente del código fuente backend.
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const VUE3_ROOT = path.resolve(__dirname, '..');
const DEFAULT_OUT_PATH = path.resolve(VUE3_ROOT, 'src/types/openapi.generated.ts');

function parseCliArgs(argv) {
  let inputPath = process.env.OPENAPI_SCHEMA_PATH || '';
  let outPath = DEFAULT_OUT_PATH;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--input' && argv[i + 1]) {
      inputPath = argv[i + 1];
      i += 1;
    } else if (argv[i] === '--output' && argv[i + 1]) {
      outPath = path.resolve(process.cwd(), argv[i + 1]);
      i += 1;
    }
  }
  if (!inputPath) {
    const candidate = path.resolve(VUE3_ROOT, 'openapi.json');
    if (fs.existsSync(candidate)) {
      inputPath = candidate;
    }
  }
  return { inputPath, outPath };
}

function mapOpenApiSchemaToTs(schema, schemasMap) {
  if (!schema || typeof schema !== 'object') return 'unknown';
  if (typeof schema.$ref === 'string') {
    const name = schema.$ref.split('/').pop() || 'unknown';
    return `components['schemas']['${name}']`;
  }
  if (Array.isArray(schema.enum) && schema.enum.length > 0) {
    return schema.enum.map((v) => (typeof v === 'string' ? `'${v}'` : String(v))).join(' | ');
  }
  if (Array.isArray(schema.anyOf) && schema.anyOf.length > 0) {
    return schema.anyOf.map((s) => mapOpenApiSchemaToTs(s, schemasMap)).join(' | ');
  }
  if (Array.isArray(schema.oneOf) && schema.oneOf.length > 0) {
    return schema.oneOf.map((s) => mapOpenApiSchemaToTs(s, schemasMap)).join(' | ');
  }
  if (schema.type === 'array') {
    const itemTs = mapOpenApiSchemaToTs(schema.items, schemasMap);
    return `Array<${itemTs}>`;
  }
  if (schema.type === 'integer' || schema.type === 'number') return 'number';
  if (schema.type === 'boolean') return 'boolean';
  if (schema.type === 'string') return 'string';
  if (schema.type === 'null') return 'null';
  if (schema.type === 'object' || schema.properties) {
    const props = schema.properties || {};
    const required = new Set(Array.isArray(schema.required) ? schema.required : []);
    const entries = Object.entries(props).map(([propName, propSchema]) => {
      const opt = required.has(propName) ? '' : '?';
      const safeProp = /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(propName) ? propName : `'${propName}'`;
      return `      ${safeProp}${opt}: ${mapOpenApiSchemaToTs(propSchema, schemasMap)};`;
    });
    if (entries.length === 0) return 'Record<string, unknown>';
    return `{\n${entries.join('\n')}\n    }`;
  }
  return 'unknown';
}

function generateFromOpenApiJson(spec) {
  const schemas = spec?.components?.schemas || {};
  const schemaBlocks = Object.keys(schemas)
    .sort()
    .map((name) => {
      const tsType = mapOpenApiSchemaToTs(schemas[name], schemas);
      const safeName = /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(name) ? name : `'${name}'`;
      return `    ${safeName}: ${tsType};`;
    });

  const paths = spec?.paths || {};
  const pathBlocks = Object.keys(paths)
    .sort()
    .map((routePath) => {
      const methodsObj = paths[routePath] || {};
      const methodLines = Object.entries(methodsObj)
        .filter(([m]) => ['get', 'post', 'put', 'patch', 'delete'].includes(m.toLowerCase()))
        .map(([method, op]) => {
          const okResp =
            op?.responses?.['200'] || op?.responses?.['201'] || op?.responses?.['202'];
          const respSchema = okResp?.content?.['application/json']?.schema;
          const respTs = respSchema ? mapOpenApiSchemaToTs(respSchema, schemas) : 'unknown';
          return `      ${method.toLowerCase()}: { response: ${respTs} };`;
        });
      return `  '${routePath}': {\n${methodLines.join('\n')}\n  };`;
    });

  return renderOutputFile(schemaBlocks, pathBlocks, 'openapi-json');
}

function mapPythonTypeToTs(pyType) {
  const clean = pyType.trim().replace(/\s+/g, ' ');
  if (/^str\b/.test(clean) || /^uuid\.UUID\b/.test(clean) || /^datetime\b/.test(clean)) {
    return 'string';
  }
  if (/^(int|float)\b/.test(clean)) return 'number';
  if (/^bool\b/.test(clean)) return 'boolean';
  if (/^list\[(.+)\]$/.test(clean)) {
    const inner = clean.match(/^list\[(.+)\]$/)?.[1] || 'unknown';
    return `Array<${mapPythonTypeToTs(inner)}>`;
  }
  if (/^dict\[/.test(clean)) return 'Record<string, unknown>';
  if (clean.includes('|')) {
    return clean
      .split('|')
      .map((part) => (part.trim() === 'None' ? 'null' : mapPythonTypeToTs(part)))
      .join(' | ');
  }
  if (/^[A-Z][A-Za-z0-9_]+$/.test(clean)) {
    return `components['schemas']['${clean}']`;
  }
  return 'unknown';
}

function generateFromFastApiMonorepo() {
  const apiDir = path.resolve(VUE3_ROOT, '../fastapi/src/api/v1');
  const schemasDir = path.resolve(VUE3_ROOT, '../fastapi/src/schemas');
  const schemaMap = new Map();
  const routeMap = new Map();

  if (fs.existsSync(schemasDir)) {
    for (const file of fs.readdirSync(schemasDir).sort()) {
      if (!file.endsWith('.py') || file === '__init__.py') continue;
      const content = fs.readFileSync(path.join(schemasDir, file), 'utf8');
      const lines = content.split(/\r?\n/);
      let currentClass = null;
      let fields = [];
      for (const line of lines) {
        const clsMatch = line.match(/^class\s+([A-Za-z0-9_]+)\s*\([^)]*BaseModel[^)]*\)\s*:/);
        if (clsMatch) {
          if (currentClass) schemaMap.set(currentClass, fields);
          currentClass = clsMatch[1];
          fields = [];
          continue;
        }
        if (currentClass && /^\S/.test(line) && line.trim() !== '') {
          schemaMap.set(currentClass, fields);
          currentClass = null;
          fields = [];
          continue;
        }
        if (currentClass) {
          const fieldMatch = line.match(/^\s{4}([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*([^=#\n]+)/);
          if (fieldMatch && !fieldMatch[1].startsWith('model_')) {
            const fname = fieldMatch[1];
            const rawType = fieldMatch[2].trim();
            const isOptional = rawType.includes('None') || line.includes('Field(default=');
            fields.push({ name: fname, tsType: mapPythonTypeToTs(rawType), optional: isOptional });
          }
        }
      }
      if (currentClass) schemaMap.set(currentClass, fields);
    }
  }

  if (fs.existsSync(apiDir)) {
    for (const file of fs.readdirSync(apiDir).sort()) {
      if (!file.endsWith('.py') || file === '__init__.py') continue;
      const content = fs.readFileSync(path.join(apiDir, file), 'utf8');
      const prefixMatch = content.match(/APIRouter\([^)]*prefix\s*=\s*["']([^"']*)["']/s);
      const prefix = prefixMatch ? prefixMatch[1] : '';
      const routeRegex = /@router\.(get|post|put|patch|delete)\(\s*["']([^"']*)["']([\s\S]*?)\)\s*\n/g;
      let m;
      while ((m = routeRegex.exec(content)) !== null) {
        const method = m[1].toLowerCase();
        const subPath = m[2];
        const argsBlock = m[3];
        const fullPath = `/api/v1${prefix}${subPath === '/' ? '' : subPath}`.replace(/\/+/g, '/');
        const respMatch = argsBlock.match(/response_model\s*=\s*([A-Za-z0-9_\[\]]+)/);
        let respTs = 'unknown';
        if (respMatch && schemaMap.has(respMatch[1])) {
          respTs = `components['schemas']['${respMatch[1]}']`;
        }
        if (!routeMap.has(fullPath)) routeMap.set(fullPath, new Map());
        routeMap.get(fullPath).set(method, respTs);
      }
    }
  }

  const schemaBlocks = [...schemaMap.keys()].sort().map((name) => {
    const fields = schemaMap.get(name) || [];
    if (fields.length === 0) return `    ${name}: Record<string, unknown>;`;
    const body = fields
      .map((f) => `      ${f.name}${f.optional ? '?' : ''}: ${f.tsType};`)
      .join('\n');
    return `    ${name}: {\n${body}\n    };`;
  });

  const pathBlocks = [...routeMap.keys()].sort().map((routePath) => {
    const methods = routeMap.get(routePath);
    const methodLines = [...methods.entries()].map(
      ([method, respTs]) => `    ${method}: { response: ${respTs} };`,
    );
    return `  '${routePath}': {\n${methodLines.join('\n')}\n  };`;
  });

  return renderOutputFile(schemaBlocks, pathBlocks, 'fastapi-ast-offline');
}

function renderOutputFile(schemaBlocks, pathBlocks, sourceMode) {
  return [
    '/* eslint-disable sonarjs/no-duplicate-string */',
    '// SPDX-License-Identifier: GPL-3.0-only',
    '// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)',
    `// Generado automáticamente por scripts/generate-api-types.mjs (${sourceMode})`,
    '',
    'export interface components {',
    '  schemas: {',
    ...schemaBlocks,
    '  };',
    '}',
    '',
    'export interface paths {',
    ...pathBlocks,
    '}',
    '',
    'export type ApiEndpointPath = keyof paths;',
    '',
  ].join('\n');
}

const { inputPath, outPath } = parseCliArgs(process.argv.slice(2));
let generated = '';
if (inputPath && fs.existsSync(inputPath)) {
  const spec = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  generated = generateFromOpenApiJson(spec);
} else {
  generated = generateFromFastApiMonorepo();
}

fs.mkdirSync(path.dirname(outPath), { recursive: true });
fs.writeFileSync(outPath, generated, 'utf8');
console.log(`✔ Tipos API OpenAPI generados en ${path.relative(VUE3_ROOT, outPath)}`);
