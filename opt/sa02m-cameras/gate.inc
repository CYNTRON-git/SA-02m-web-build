# The cloud relay reaches the panel via loopback. Never trust forwarded addresses.
allow 10.0.0.0/8;
allow 172.16.0.0/12;
allow 192.168.0.0/16;
deny all;
if ($http_x_forwarded_for != "") { return 403; }
if ($http_x_forwarded_host != "") { return 403; }
if ($http_x_forwarded_proto != "") { return 403; }
if ($http_forwarded != "") { return 403; }
if ($http_sec_fetch_site !~* "^(same-origin|none|)$") { return 403; }
auth_request /_camera_session;
limit_conn sa02m_camera_sess 6;
add_header Cache-Control "private, no-store" always;
add_header Cross-Origin-Resource-Policy "same-origin" always;
add_header X-Content-Type-Options "nosniff" always;
add_header Referrer-Policy "no-referrer" always;
access_log off;
# Do not log camera paths, headers or query strings.
error_log /dev/null crit;
