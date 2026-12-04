// Fixed upstream; bind only the explicitly configured private IPv4 address.
package main

import (
	"crypto/tls"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"time"
)

func main() {
	if len(os.Args) != 5 {
		log.Fatal("expected private address, backend port, certificate, key")
	}
	host, _, err := net.SplitHostPort(os.Args[1])
	ip := net.ParseIP(host)
	if err != nil || ip == nil || !(ip.IsPrivate() || ip.IsLoopback()) {
		log.Fatal("expected private address")
	}
	upstream := &url.URL{Scheme: "http", Host: net.JoinHostPort("127.0.0.1", os.Args[2])}
	proxy := &httputil.ReverseProxy{Rewrite: func(r *httputil.ProxyRequest) {
		r.SetURL(upstream)
		r.Out.Header.Del("X-Remote-User")
		r.Out.Header.Del("X-Forwarded-User")
	}}
	cert, err := tls.LoadX509KeyPair(os.Args[3], os.Args[4])
	if err != nil {
		log.Fatal(err)
	}
	listener, err := net.Listen("tcp4", os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	srv := &http.Server{Handler: proxy, ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 5 * time.Second,
		WriteTimeout: 8 * time.Second, IdleTimeout: 8 * time.Second, MaxHeaderBytes: 16384,
		TLSConfig: &tls.Config{MinVersion: tls.VersionTLS13, Certificates: []tls.Certificate{cert}}}
	fmt.Println("ready")
	log.Fatal(srv.Serve(tls.NewListener(listener, srv.TLSConfig)))
}
