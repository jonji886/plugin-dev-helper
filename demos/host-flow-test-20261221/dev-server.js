'use strict';
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const files = {'/manifest.json':'application/json; charset=utf-8','/page.html':'text/html; charset=utf-8','/page.js':'text/javascript; charset=utf-8','/vm.js':'text/javascript; charset=utf-8'};
const server = http.createServer((req,res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
  res.setHeader('Cache-Control','no-store');
  if (req.method === 'OPTIONS') { res.writeHead(204); return res.end(); }
  const name = (req.url || '').split('?')[0];
  if (req.method !== 'GET' || !files[name]) { res.writeHead(404); return res.end('Not found'); }
  fs.readFile(path.join(__dirname,name), (err, data) => { if(err){res.writeHead(500); return res.end('Read failed');} res.writeHead(200, {'Content-Type':files[name]}); res.end(data); });
});
server.listen(18080,'127.0.0.1',()=>console.log('Plugin dev server: http://127.0.0.1:18080/manifest.json'));
