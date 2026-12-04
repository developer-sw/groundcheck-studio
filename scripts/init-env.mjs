import { readFileSync, writeFileSync } from 'node:fs';
import { randomBytes } from 'node:crypto';

const template = readFileSync(new URL('../.env.example', import.meta.url), 'utf8');
const configured = template.replace(/^(POSTGRES_PASSWORD|S3_SECRET_KEY)=$/gm,
  (_, name) => name + '=' + randomBytes(32).toString('hex'));
try {
  writeFileSync(new URL('../.env', import.meta.url), configured, { flag: 'wx', mode: 0o600 });
  console.log('Created .env for local development.');
} catch (error) {
  if (error.code !== 'EEXIST') throw error;
  console.log('Using existing .env.');
}
