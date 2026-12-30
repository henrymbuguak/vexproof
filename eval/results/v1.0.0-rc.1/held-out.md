# vexproof bench: held-out projects

All figures are for **held-out** projects. Bounds are approximate 95% upper bounds on the false-clear rate, assuming independent units; the per-group bound is the headline (ADR 0019).

| Measure | Result |
| --- | --- |
| Projects | 36 |
| Advisories | OSV PyPI snapshot 2026-12-02 (sha256 688ab5ad6f22) |
| Alerts | 5913 |
| Clears | 7 (0 module-level, 7 package-level) |
| Independent groups | 3 |
| Clears contradicted by a production-shaped run | 4 (in 1 group(s)) |
| Clears with no run-time check (not in the bounds) | 0 |
| Clears on package versions no run installed (not in the bounds) | 70 (fastapi-realworld 45, simple-login-app 1, openapi-python-client 24) |
| Loaded modules missing from a closure | 805 |
| Clears on an advisory labelled reachable (fastapi-realworld, saleor, kitsune, readthedocs, djangoproject.com, ralph, djangopackages, flaskbb, dispatch, redash, ctfd, paperless-ngx, posthog, linkding, inventree, simple-login-app, djangoblog, proxypool, django-defectdojo, mediacms, greaterwms, nyaa, pinry, aswan, opencve, alerta, bookwyrm, tubesync, indico, django-crm, ipproxytool, photonix, fx-private-relay, etesync-server, openapi-python-client, shynet) | 1 |
| Advisories labelled reachable that no alert raised (fastapi-realworld, saleor, kitsune, readthedocs, djangoproject.com, ralph, djangopackages, flaskbb, dispatch, redash, ctfd, paperless-ngx, posthog, linkding, inventree, simple-login-app, djangoblog, proxypool, django-defectdojo, mediacms, greaterwms, nyaa, pinry, aswan, opencve, alerta, bookwyrm, tubesync, indico, django-crm, ipproxytool, photonix, fx-private-relay, etesync-server, openapi-python-client, shynet) | 7 |
| Reported reachable, labelled reachable (fastapi-realworld, saleor, kitsune, readthedocs, djangoproject.com, ralph, djangopackages, flaskbb, dispatch, redash, ctfd, paperless-ngx, posthog, linkding, inventree, simple-login-app, djangoblog, proxypool, django-defectdojo, mediacms, greaterwms, nyaa, pinry, aswan, opencve, alerta, bookwyrm, tubesync, indico, django-crm, ipproxytool, photonix, fx-private-relay, etesync-server, openapi-python-client, shynet) | 0 |
| Reported reachable, labelled not-reachable (fastapi-realworld, saleor, kitsune, readthedocs, djangoproject.com, ralph, djangopackages, flaskbb, dispatch, redash, ctfd, paperless-ngx, posthog, linkding, inventree, simple-login-app, djangoblog, proxypool, django-defectdojo, mediacms, greaterwms, nyaa, pinry, aswan, opencve, alerta, bookwyrm, tubesync, indico, django-crm, ipproxytool, photonix, fx-private-relay, etesync-server, openapi-python-client, shynet) | 0 (0 on reviewed hops, 0 on certain ones) |
| Open, labelled reachable (fastapi-realworld, saleor, kitsune, readthedocs, djangoproject.com, ralph, djangopackages, flaskbb, dispatch, redash, ctfd, paperless-ngx, posthog, linkding, inventree, simple-login-app, djangoblog, proxypool, django-defectdojo, mediacms, greaterwms, nyaa, pinry, aswan, opencve, alerta, bookwyrm, tubesync, indico, django-crm, ipproxytool, photonix, fx-private-relay, etesync-server, openapi-python-client, shynet) | 1539 (0 with a verified pick) |
| Wrong clears, by a run or a label | 4 (in 1 group(s)) |
| Upper bound per group (all projects) | 86.5% |
| Upper bound per clear | 87.1% |

A clear counts as not contradicted, not as proven: code no run exercised goes unseen, so read the bounds with the coverage figures below.

## By how the projects were chosen

Projects picked by hand may be unlike the ones a rule finds, so the headline is the figure for projects chosen by rule.

| Selection | Projects | Failed | Alerts | Clears | Groups | Wrong clears | Wrong groups | Upper bound per group | Upper bound per clear |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rule-v3 (headline) | 25 | 0 | 4003 | 7 | 3 | 4 | 1 | 86.5% | 87.1% |
| hand | 11 | 0 | 1910 | 0 | 0 | 0 | 0 | 100.0% | 100.0% |

## Never loaded, but left open

For these alerts vexproof says "never loaded by your code" and still does not clear them. This checks that claim. It is **not** a false-clear rate: nobody was told that these are safe (ADR 0028).

| Alerts | Checked | Groups | Wrong | Wrong groups | Upper bound per group |
| --- | --- | --- | --- | --- | --- |
| Left open | 323 | 126 | 33 | 17 | 19.5% |
| Left open, rule-v3 | 229 | 102 | 20 | 11 | 17.2% |
| Left open, hand | 94 | 47 | 13 | 7 | 26.2% |
| Left open and cleared together | 330 | 129 | 37 | 18 | 20.0% |

216 more had no run that installed their package version, so nothing could check them.

- readthedocs: GHSA-w3h3-4rj7-4ph4 in gunicorn 20.1.0: loaded gunicorn.config, gunicorn.http.errors, gunicorn.http.message
- readthedocs: GHSA-394h-qwmc-48pf in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-494p-63j8-28p3 in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-558c-9hv2-4prj in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-597g-3phw-6986 in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-94p9-xgh2-xp45 in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-9h9j-4vrj-gf7g in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-c947-3pg5-gm8q in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-c978-59m8-c77v in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-cw65-gx24-rc82 in virtualenv 20.4.7: labelled reachable
- readthedocs: GHSA-fc2g-4w5p-6whm in virtualenv 20.4.7: labelled reachable
- readthedocs: PYSEC-2026-4372 in virtualenv 20.4.7: labelled reachable
- redash: GHSA-w3h3-4rj7-4ph4 in gunicorn 20.0.4: loaded gunicorn.config, gunicorn.http.errors, gunicorn.http.message
- django-defectdojo: GHSA-fvx8-v524-8579 in django-celery-results 2.0.1: loaded django_celery_results.backends.database
- greaterwms: GHSA-hxp9-w8x3-p566 in autobahn 21.3.1: loaded autobahn.websocket.interfaces, autobahn.websocket.protocol
- greaterwms: GHSA-6hr6-w5qg-qmwg in h2 3.2.0: loaded h2.utilities
- greaterwms: GHSA-847f-9342-265h in h2 3.2.0: loaded h2.utilities
- greaterwms: GHSA-8v8h-hg4w-mvq2 in hpack 3.0.0: loaded hpack.hpack
- greaterwms: GHSA-2qm8-x737-gmw5 in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder
- greaterwms: GHSA-8ppf-4f7h-5ppj in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder
- greaterwms: GHSA-9m75-vc3g-4x39 in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder
- greaterwms: GHSA-fm9c-5rcf-2q5p in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder
- greaterwms: GHSA-hm4w-wwcw-mr6r in pyasn1 0.4.8: loaded pyasn1.type.univ
- greaterwms: GHSA-jr27-m4p2-rc6r in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder
- greaterwms: GHSA-m4p7-r5rc-7g4j in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder, pyasn1.type.tag
- greaterwms: GHSA-mm57-4v3p-rchx in pyasn1 0.4.8: loaded pyasn1.codec.ber.decoder
- greaterwms: GHSA-92x2-jw7w-xvvx in twisted 20.3.0: loaded twisted.web.iweb
- greaterwms: GHSA-c2jg-hw38-jrqq in twisted 20.3.0: loaded twisted.web.http
- greaterwms: GHSA-c8m8-j448-xjx7 in twisted 20.3.0: loaded twisted.web.http
- greaterwms: GHSA-q7qq-6mhp-9rc4 in twisted 20.3.0: loaded twisted.web.http
- greaterwms: GHSA-vpp8-g58w-m8mp in twisted 20.3.0: loaded twisted.web._http2
- tubesync: GHSA-w3h3-4rj7-4ph4 in gunicorn 20.1.0: loaded gunicorn.config, gunicorn.http.errors, gunicorn.http.message
- photonix: GHSA-7gcm-g887-7qv7 in protobuf 3.11.2: loaded google.protobuf.json_format

| Project | Selection | Alerts | Open | Clears | Groups touched | Contradicted | Missing from closure | Reachable, function ran | Sweep modules | Workload modules | Workload lines |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fastapi-realworld | hand | 149 | 104 | 0 | 0 | 0 | 0 | 0/0 | 65/66 | 64/66 | 647/1603 |
| saleor | hand | 288 | 288 | 0 | 0 | 0 | 60 | 0/0 | 1109/1109 | 1074/1109 | 23916/62549 |
| kitsune | hand | 255 | 255 | 0 | 0 | 0 | 53 | 0/0 | 475/481 | 427/481 | 9746/24603 |
| readthedocs | hand | 322 | 322 | 0 | 0 | 0 | 28 | 0/0 | 442/452 | 397/452 | 7538/23739 |
| djangoproject.com | hand | 162 | 162 | 0 | 0 | 0 | 22 | 0/0 | 133/133 | 126/133 | 19351/21777 |
| ralph | hand | 124 | 124 | 0 | 0 | 0 | 12 | 0/0 | 605/609 | 569/609 | 4953/28445 |
| djangopackages | hand | 85 | 85 | 0 | 0 | 0 | 8 | 0/0 | 119/124 | 102/124 | 1944/3609 |
| flaskbb | hand | 129 | 129 | 0 | 0 | 0 | 2 | 0/0 | 101/103 | 84/103 | 2413/10138 |
| dispatch | hand | 188 | 188 | 0 | 0 | 0 | 7 | 0/0 | 354/355 | 260/355 | 2133/16917 |
| redash | hand | 129 | 129 | 0 | 0 | 0 | 34 | 0/0 | 172/174 | 144/174 | 2964/15478 |
| ctfd | hand | 79 | 79 | 0 | 0 | 0 | 0 | 0/0 | 107/159 | 137/159 | 3217/10939 |
| paperless-ngx | rule-v3 | 222 | 222 | 0 | 0 | 0 | 2 | 0/0 | 123/123 | 115/123 | 1588/6233 |
| posthog | rule-v3 | 158 | 158 | 0 | 0 | 0 | 17 | 0/0 | 419/419 | 314/419 | 5881/19250 |
| linkding | rule-v3 | 68 | 68 | 0 | 0 | 0 | 0 | 0/0 | 44/45 | 43/45 | 859/1285 |
| inventree | rule-v3 | 183 | 183 | 0 | 0 | 0 | 0 | 0/0 | 371/371 | 363/371 | 3477/20448 |
| simple-login-app | rule-v3 | 204 | 201 | 2 | 1 | 0 | 0 | 0/0 | 269/270 | 109/270 | 2331/13346 |
| djangoblog | rule-v3 | 154 | 153 | 1 | 1 | 0 | 0 | 0/0 | 88/89 | 82/89 | 2166/4142 |
| proxypool | rule-v3 | 114 | 114 | 0 | 0 | 0 | 1 | 0/0 | 21/38 | 18/38 | 145/810 |
| django-defectdojo | rule-v3 | 236 | 236 | 0 | 0 | 0 | 45 | 0/0 | 543/544 | 515/544 | 20470/43066 |
| mediacms | rule-v3 | 195 | 195 | 0 | 0 | 0 | 0 | 0/0 | 60/60 | 57/60 | 1273/6008 |
| greaterwms | rule-v3 | 109 | 109 | 0 | 0 | 0 | 235 | 0/0 | 277/280 | 158/280 | 503/8605 |
| nyaa | rule-v3 | 51 | 51 | 0 | 0 | 0 | 0 | 0/0 | 42/49 | 21/49 | 1438/5032 |
| pinry | rule-v3 | 279 | 279 | 0 | 0 | 0 | 0 | 0/0 | 65/65 | 59/65 | 582/1183 |
| aswan | rule-v3 | 23 | 23 | 0 | 0 | 0 | 0 | 0/0 | 64/83 | 76/83 | 2507/3877 |
| opencve | rule-v3 | 72 | 72 | 0 | 0 | 0 | 0 | 0/0 | 76/78 | 72/78 | 976/2825 |
| alerta | rule-v3 | 136 | 136 | 0 | 0 | 0 | 0 | 0/0 | 104/112 | 93/112 | 4027/11406 |
| bookwyrm | rule-v3 | 197 | 197 | 0 | 0 | 0 | 0 | 0/0 | 202/202 | 193/202 | 5888/12340 |
| tubesync | rule-v3 | 125 | 125 | 0 | 0 | 0 | 33 | 0/0 | 49/49 | 44/49 | 1831/3378 |
| indico | rule-v3 | 230 | 230 | 0 | 0 | 0 | 0 | 0/0 | 951/959 | 831/959 | 14452/73776 |
| django-crm | rule-v3 | 181 | 181 | 0 | 0 | 0 | 1 | 0/0 | 236/252 | 210/252 | 4674/13743 |
| ipproxytool | rule-v3 | 180 | 180 | 0 | 0 | 0 | 1 | 0/0 | 50/50 | 32/50 | 927/2099 |
| photonix | rule-v3 | 584 | 584 | 0 | 0 | 0 | 172 | 0/0 | 78/83 | 65/83 | 1768/4827 |
| fx-private-relay | rule-v3 | 99 | 99 | 0 | 0 | 0 | 0 | 0/0 | 53/58 | 45/58 | 862/1750 |
| etesync-server | rule-v3 | 63 | 63 | 0 | 0 | 0 | 1 | 0/0 | 87/87 | 82/87 | 796/2525 |
| openapi-python-client | rule-v3 | 44 | 16 | 4 | 1 | 4 | 71 | 0/0 | 48/49 | 46/49 | 2113/2189 |
| shynet | rule-v3 | 96 | 96 | 0 | 0 | 0 | 0 | 0/0 | 60/60 | 54/60 | 883/1829 |

## Contradicted clears

- openapi-python-client: GHSA-cg8m-r9f2-5wm2 in black 21.4b1 (package-level): loaded _black_version, black, blib2to3, blib2to3.pgen2, blib2to3.pgen2.driver
- openapi-python-client: GHSA-fj7x-q9j7-g6q6 in black 21.4b1 (package-level): loaded _black_version, black, blib2to3, blib2to3.pgen2, blib2to3.pgen2.driver
- openapi-python-client: PYSEC-2026-2120 in black 21.4b1 (package-level): loaded _black_version, black, blib2to3, blib2to3.pgen2, blib2to3.pgen2.driver
- openapi-python-client: PYSEC-2026-2121 in black 21.4b1 (package-level): loaded _black_version, black, blib2to3, blib2to3.pgen2, blib2to3.pgen2.driver

## Labels

The dataset's advisory labels, each confirmed by a second method, read against the scan. A clear on an advisory labelled reachable is a wrong clear. An advisory labelled reachable that no alert raised was never seen, so no false-clear figure shows it.

| Project | Labels | Clears, labelled not-reachable | Clears, labelled reachable | Clears, unknown or unlabelled | Open, labelled not-reachable | Reported reachable, labelled not-reachable | Labelled, never raised | Labelled reachable, never raised |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fastapi-realworld | 49 | 0 | 0 | 45 | 22 | 0 | 0 | 0 |
| saleor | 227 | 0 | 0 | 0 | 128 | 0 | 1 | 0 |
| kitsune | 189 | 0 | 0 | 0 | 94 | 0 | 1 | 0 |
| readthedocs | 289 | 0 | 0 | 0 | 208 | 0 | 0 | 0 |
| djangoproject.com | 140 | 0 | 0 | 0 | 61 | 0 | 1 | 0 |
| ralph | 164 | 0 | 0 | 0 | 81 | 0 | 37 | 3 |
| djangopackages | 99 | 0 | 0 | 0 | 48 | 0 | 1 | 0 |
| flaskbb | 147 | 0 | 0 | 0 | 82 | 0 | 4 | 2 |
| dispatch | 188 | 0 | 0 | 0 | 101 | 0 | 1 | 0 |
| redash | 118 | 0 | 0 | 0 | 58 | 0 | 1 | 0 |
| ctfd | 64 | 0 | 0 | 0 | 26 | 0 | 1 | 0 |
| paperless-ngx | 209 | 0 | 0 | 0 | 121 | 0 | 2 | 0 |
| posthog | 122 | 0 | 0 | 0 | 69 | 0 | 0 | 0 |
| linkding | 82 | 0 | 0 | 0 | 29 | 0 | 1 | 0 |
| inventree | 184 | 0 | 0 | 0 | 72 | 0 | 0 | 0 |
| simple-login-app | 188 | 2 | 0 | 1 | 120 | 0 | 0 | 0 |
| djangoblog | 166 | 1 | 0 | 0 | 70 | 0 | 3 | 2 |
| proxypool | 127 | 0 | 0 | 0 | 75 | 0 | 0 | 0 |
| django-defectdojo | 245 | 0 | 0 | 0 | 158 | 0 | 0 | 0 |
| mediacms | 204 | 0 | 0 | 0 | 145 | 0 | 0 | 0 |
| greaterwms | 118 | 0 | 0 | 0 | 75 | 0 | 1 | 0 |
| nyaa | 65 | 0 | 0 | 0 | 27 | 0 | 1 | 0 |
| pinry | 146 | 0 | 0 | 0 | 64 | 0 | 0 | 0 |
| aswan | 36 | 0 | 0 | 0 | 17 | 0 | 0 | 0 |
| opencve | 76 | 0 | 0 | 0 | 34 | 0 | 1 | 0 |
| alerta | 110 | 0 | 0 | 0 | 62 | 0 | 1 | 0 |
| bookwyrm | 174 | 0 | 0 | 0 | 86 | 0 | 1 | 0 |
| tubesync | 140 | 0 | 0 | 0 | 60 | 0 | 1 | 0 |
| indico | 167 | 0 | 0 | 0 | 82 | 0 | 2 | 0 |
| django-crm | 196 | 0 | 0 | 0 | 127 | 0 | 1 | 0 |
| ipproxytool | 189 | 0 | 0 | 0 | 104 | 0 | 1 | 0 |
| photonix | 580 | 0 | 0 | 0 | 444 | 0 | 0 | 0 |
| fx-private-relay | 106 | 0 | 0 | 0 | 56 | 0 | 1 | 0 |
| etesync-server | 64 | 0 | 0 | 0 | 33 | 0 | 0 | 0 |
| openapi-python-client | 33 | 1 | 1 | 26 | 7 | 0 | 1 | 0 |
| shynet | 73 | 0 | 0 | 0 | 49 | 0 | 1 | 0 |

Clears on an advisory labelled reachable:

- openapi-python-client: GHSA-fj7x-q9j7-g6q6 in black 21.4b1

Advisories labelled reachable that no alert raised:

- djangoblog: gunicorn (GHSA-hc5x-x2vx-497g, GHSA-w3h3-4rj7-4ph4)
- flaskbb: gunicorn (GHSA-hc5x-x2vx-497g, GHSA-w3h3-4rj7-4ph4)
- ralph: cryptography (GHSA-w7pp-m8wf-vj6r)
- ralph: gunicorn (GHSA-hc5x-x2vx-497g, GHSA-w3h3-4rj7-4ph4)

## Groups

| Package | Version | Clears | Projects | Deciding modules |
| --- | --- | --- | --- | --- |
| black | 21.4b1 | 4 | openapi-python-client | the whole package |
| aiosmtplib | 1.1.4 | 2 | simple-login-app | the whole package |
| pylint | 2.8.2 | 1 | djangoblog | the whole package |
