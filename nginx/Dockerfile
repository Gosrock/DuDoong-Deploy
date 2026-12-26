FROM nginx:1.30.9
COPY ./nginx.conf /etc/nginx/nginx.conf
COPY ./proxy_headers.conf /etc/nginx/proxy_headers.conf
COPY ./site.conf /etc/nginx/site.conf
COPY ./tls.conf /etc/nginx/tls.conf
COPY ./admin_ip_acl.conf /etc/nginx/admin_ip_acl.conf
COPY ./default.conf /etc/nginx/conf.d/default.conf
COPY ./geo /etc/nginx/geo
COPY ./start.sh /start.sh
CMD ["/bin/bash", "/start.sh"]
