// The two ends of the benchmark: a pretend Claude that is quick enough not to be what's measured, and a client.
//
//	load serve DIR                      a CONNECT proxy with api.anthropic.com behind it; prints its port
//	load ask -url U -body F -headers F  sends requests and prints what it saw as JSON
package main

import (
	"bufio"
	"bytes"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

func must(err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

type queue struct {
	conns chan net.Conn
	addr  net.Addr
}

func (q *queue) Accept() (net.Conn, error) { return <-q.conns, nil }
func (q *queue) Close() error              { return nil }
func (q *queue) Addr() net.Addr            { return q.addr }

func serve(dir string) {
	var events, gap, conns atomic.Int64
	events.Store(5)
	l, err := net.Listen("tcp", "127.0.0.1:0")
	must(err)
	q := &queue{make(chan net.Conn, 1024), l.Addr()}
	claude := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		if !strings.HasPrefix(r.URL.Path, "/v1/messages") {
			http.Error(w, `{"error":"no such page"}`, 404)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		out := http.NewResponseController(w)
		say := func(kind, more string) {
			fmt.Fprintf(w, "event: %s\ndata: {\"type\":\"%s\"%s}\n\n", kind, kind, more)
			_ = out.Flush()
		}
		say("message_start", `,"message":{"id":"msg_01","type":"message","role":"assistant","model":"claude-opus-5-6","content":[],"stop_reason":null,"stop_sequence":null,"usage":{"input_tokens":9,"output_tokens":1}}`)
		say("content_block_start", `,"index":0,"content_block":{"type":"text","text":""}`)
		n, pause := events.Load(), time.Duration(gap.Load())*time.Millisecond
		for i := int64(0); i < n; i++ {
			if pause > 0 {
				time.Sleep(pause)
			}
			say("content_block_delta", fmt.Sprintf(`,"index":0,"delta":{"type":"text_delta","text":"@%d@ some words"}`, time.Now().UnixNano()))
		}
		say("content_block_stop", `,"index":0`)
		say("message_delta", `,"delta":{"stop_reason":"end_turn","stop_sequence":null},"usage":{"output_tokens":40}`)
		say("message_stop", "")
	})
	inner := &http.Server{Handler: claude, ErrorLog: log.New(io.Discard, "", 0)}
	go func() { must(inner.ServeTLS(q, dir+"/s.pem", dir+"/s.key")) }()
	fmt.Println(l.Addr().(*net.TCPAddr).Port)
	must(http.Serve(l, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect {
			e, _ := strconv.ParseInt(r.URL.Query().Get("events"), 10, 64)
			g, _ := strconv.ParseInt(r.URL.Query().Get("gap"), 10, 64)
			events.Store(e)
			gap.Store(g)
			fmt.Fprint(w, conns.Swap(0)) // connections since the last time
			return
		}
		c, _, err := w.(http.Hijacker).Hijack()
		if err != nil {
			return
		}
		_, _ = c.Write([]byte("HTTP/1.1 200 Connected\r\n\r\n"))
		conns.Add(1)
		q.conns <- c
	})))
}

type seen struct{ first, whole, lags []float64 }

func ask(args []string) {
	f := flag.NewFlagSet("ask", flag.ExitOnError)
	to, bodyFile, headFile := f.String("url", "", ""), f.String("body", "", ""), f.String("headers", "", "")
	via, ca, session := f.String("via", "", "a CONNECT proxy"), f.String("ca", "", ""), f.String("session", "", "text to make different for every client")
	clients, total, secs := f.Int("clients", 1, ""), f.Int("n", 0, "requests in all"), f.Float64("secs", 0, "or how long")
	must(f.Parse(args))
	body, err := os.ReadFile(*bodyFile)
	must(err)
	rawHead, err := os.ReadFile(*headFile)
	must(err)
	t := &http.Transport{MaxIdleConnsPerHost: *clients, MaxIdleConns: *clients, ForceAttemptHTTP2: true, DisableCompression: true}
	if *via != "" {
		u, err := url.Parse(*via)
		must(err)
		pem, err := os.ReadFile(*ca)
		must(err)
		pool := x509.NewCertPool()
		pool.AppendCertsFromPEM(pem)
		t.Proxy, t.TLSClientConfig = http.ProxyURL(u), &tls.Config{RootCAs: pool}
	}
	c := &http.Client{Transport: t, Timeout: 60 * time.Second}
	var started, failed atomic.Int64
	var lock sync.Mutex
	var all seen
	why := map[string]int{}
	one := func(b []byte, head map[string]string) (seen, error) {
		var s seen
		r, err := http.NewRequest("POST", *to, bytes.NewReader(b))
		if err != nil {
			return s, err
		}
		for k, v := range head {
			r.Header.Set(k, v)
		}
		at := time.Now()
		a, err := c.Do(r)
		if err != nil {
			return s, err
		}
		defer a.Body.Close()
		if a.StatusCode != 200 {
			_, _ = io.Copy(io.Discard, a.Body)
			return s, fmt.Errorf("status %d", a.StatusCode)
		}
		lines, ended := bufio.NewScanner(a.Body), false
		for lines.Scan() {
			now, line := time.Now(), lines.Text()
			if len(s.first) == 0 {
				s.first = append(s.first, now.Sub(at).Seconds()*1000)
			}
			if p := strings.Split(line, "@"); len(p) == 3 {
				if sent, err := strconv.ParseInt(p[1], 10, 64); err == nil {
					s.lags = append(s.lags, float64(now.UnixNano()-sent)/1e6)
				}
			}
			ended = ended || strings.Contains(line, "event: message_stop")
		}
		if err := lines.Err(); err != nil {
			return s, err
		}
		if !ended {
			return s, fmt.Errorf("cut short")
		}
		s.whole = append(s.whole, time.Since(at).Seconds()*1000)
		return s, nil
	}
	began := time.Now()
	var wait sync.WaitGroup
	for w := range *clients {
		wait.Go(func() {
			b, head := bytes.Clone(body), map[string]string{}
			text := string(rawHead)
			if *session != "" {
				own := fmt.Sprintf("%08x%s", w+1, (*session)[8:])
				b, text = bytes.ReplaceAll(b, []byte(*session), []byte(own)), strings.ReplaceAll(text, *session, own)
			}
			must(json.Unmarshal([]byte(text), &head))
			for {
				k := started.Add(1)
				if (*total > 0 && k > int64(*total)) || (*secs > 0 && time.Since(began).Seconds() > *secs) {
					return
				}
				s, err := one(b, head)
				lock.Lock()
				if err != nil {
					failed.Add(1)
					why[err.Error()]++
				} else {
					all.first, all.whole, all.lags = append(all.first, s.first...), append(all.whole, s.whole...), append(all.lags, s.lags...)
				}
				lock.Unlock()
			}
		})
	}
	wait.Wait()
	took := time.Since(began).Seconds()
	at := func(v []float64, q float64) float64 {
		if len(v) == 0 {
			return -1
		}
		slices.Sort(v)
		return v[min(len(v)-1, int(q*float64(len(v))))]
	}
	must(json.NewEncoder(os.Stdout).Encode(map[string]any{"done": len(all.whole), "failed": failed.Load(), "why": why, "secs": took, "rate": float64(len(all.whole)) / took,
		"first50": at(all.first, .5), "first99": at(all.first, .99), "whole50": at(all.whole, .5), "whole99": at(all.whole, .99), "lag50": at(all.lags, .5), "lag99": at(all.lags, .99)}))
}

func main() {
	if len(os.Args) == 3 && os.Args[1] == "serve" {
		serve(os.Args[2])
	} else if len(os.Args) > 2 && os.Args[1] == "ask" {
		ask(os.Args[2:])
	} else {
		must(fmt.Errorf("load serve DIR | load ask -url U -body F -headers F ..."))
	}
}
