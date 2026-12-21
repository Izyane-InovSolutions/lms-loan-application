// TEST-ONLY: the reverse proxy in front of the backend, as a deployment's edge is in production. Everything
// goes to Django until a test says which paths another backend answers ("node", the name the Node API had), so
// the activation check (backend/applications/activation.py, pointed here with LOS_PROBE_URL) meets a mixed set-up.
// With no OTHER_URL the edge stands in for that other backend itself: it answers those paths 404, as a server
// without them would, and without Django's probe signature.
//
//   node frontend/tests/e2e/buyouts/edge.mjs PORT DJANGO_URL [OTHER_URL]
//   POST /__edge {"node": ["/api/v1/applications/:id/actions"]}   which paths the other backend answers (":id" is any one part)
//   GET  /__edge                                                   the current list, and who answered how often
import http from 'node:http'

const [port, django, node] = process.argv.slice(2)
const BACKENDS = { django: new URL(django), node: node ? new URL(node) : null }
let toNode = []
const answered = { django: 0, node: 0 }

const matches = (path) =>
  toNode.some((wanted) => {
    const ask = wanted.split('/')
    const got = path.split('/')
    return ask.length <= got.length && ask.every((part, index) => part === ':id' || part === got[index])
  })

const control = (req, res) => {
  let raw = ''
  req.on('data', (chunk) => (raw += chunk))
  req.on('end', () => {
    if (req.method === 'POST') toNode = JSON.parse(raw).node
    res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ node: toNode, answered }))
  })
}

http
  .createServer((req, res) => {
    const path = req.url.split('?')[0]
    if (path === '/__edge') return control(req, res)
    const name = matches(path) ? 'node' : 'django'
    const target = BACKENDS[name]
    answered[name] += 1
    if (!target) {
      req.resume()
      return res.writeHead(404, { 'content-type': 'application/json' }).end(JSON.stringify({ code: 'not_found', message: 'Not found.' }))
    }
    const upstream = http.request({ hostname: target.hostname, port: target.port, method: req.method, path: req.url, headers: req.headers }, (answer) => {
      res.writeHead(answer.statusCode, answer.headers)
      answer.pipe(res)
    })
    upstream.on('error', (error) => {
      if (!res.headersSent) res.writeHead(502)
      res.end(error.message)
    })
    return req.pipe(upstream)
  })
  .listen(Number(port), '127.0.0.1')
