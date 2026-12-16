// Copyright 2026 The Outline Authors
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package outlinecaddy

import (
	"bufio"
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/caddyserver/caddy/v2/modules/caddyhttp"
	gorilla "github.com/gorilla/websocket"
	"github.com/mholt/caddy-l4/layer4"
	"go.uber.org/zap"
	"golang.getoutline.org/sdk/transport"
	"golang.getoutline.org/sdk/x/websocket"
)

// unwrapOnlyResponseWriter mimics the writers Caddy hands to handlers since
// v2.11.5: the underlying connection is reachable through Unwrap (and thus
// http.ResponseController) but the writer does not implement http.Hijacker.
type unwrapOnlyResponseWriter struct {
	http.ResponseWriter
}

func (w unwrapOnlyResponseWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }

func newTestWebSocketHandler(t *testing.T, next layer4.NextHandler) *WebSocketHandler {
	t.Helper()

	return &WebSocketHandler{
		Type:            StreamConnectionType,
		compiledHandler: next,
		logger:          slog.New(slog.DiscardHandler),
		zlogger:         zap.NewNop(),
	}
}

func TestWebSocketHandler_UpgradeThroughWrappedWriter(t *testing.T) {
	for _, tc := range []struct {
		name string
		wrap func(http.ResponseWriter) http.ResponseWriter
	}{
		{"writer implements Hijacker", func(w http.ResponseWriter) http.ResponseWriter { return w }},
		{"writer only implements Unwrap", func(w http.ResponseWriter) http.ResponseWriter {
			return unwrapOnlyResponseWriter{ResponseWriter: w}
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var handled atomic.Int32

			echo := layer4.NextHandlerFunc(func(cx *layer4.Connection, _ layer4.Handler) error {
				handled.Add(1)
				if got := cx.GetVar(outlineConnectionTypeCtxKey); got != StreamConnectionType {
					t.Errorf("connection type var = %v, want %v", got, StreamConnectionType)
				}
				_, err := io.Copy(cx, cx)
				return err
			})

			h := newTestWebSocketHandler(t, echo)

			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if err := h.ServeHTTP(tc.wrap(w), r, nil); err != nil {
					t.Errorf("ServeHTTP() error = %v", err)
				}
			}))
			defer srv.Close()

			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()

			addr := strings.TrimPrefix(srv.URL, "http://")

			connect, err := websocket.NewStreamEndpoint("ws://"+addr+"/tcp", &transport.TCPEndpoint{Address: addr})
			if err != nil {
				t.Fatalf("NewStreamEndpoint() error = %v", err)
			}

			conn, err := connect(ctx)
			if err != nil {
				t.Fatalf("websocket upgrade failed: %v", err)
			}
			defer conn.Close()

			want := bytes.Repeat([]byte("outline"), 1000)
			if _, err := conn.Write(want); err != nil {
				t.Fatalf("Write() error = %v", err)
			}

			conn.SetReadDeadline(time.Now().Add(5 * time.Second))
			got := make([]byte, len(want))

			if _, err := io.ReadFull(conn, got); err != nil {
				t.Fatalf("ReadFull() error = %v", err)
			}

			if !bytes.Equal(got, want) {
				t.Fatalf("echo mismatch: got %d bytes, want %d", len(got), len(want))
			}

			if handled.Load() != 1 {
				t.Fatalf("connection handler invoked %d times, want 1", handled.Load())
			}
		})
	}
}

func TestWebSocketHandler_RejectsNonUpgradeRequest(t *testing.T) {
	var handled atomic.Int32

	h := newTestWebSocketHandler(t, layer4.NextHandlerFunc(func(*layer4.Connection, layer4.Handler) error {
		handled.Add(1)
		return nil
	}))

	rec := httptest.NewRecorder() // Implements neither Hijacker nor Unwrap.
	req := httptest.NewRequest(http.MethodGet, "/tcp", nil)

	if err := h.ServeHTTP(rec, req, nil); err != nil {
		t.Fatalf("ServeHTTP() error = %v, want nil", err)
	}

	if rec.Code < http.StatusBadRequest {
		t.Errorf("status = %d, want a client or server error", rec.Code)
	}

	if handled.Load() != 0 {
		t.Errorf("connection handler invoked %d times, want 0", handled.Load())
	}
}

func TestWebSocketHandler_CaddyWSSShutdownReturnsPromptly(t *testing.T) {
	// Obtain a trusted test certificate without maintaining a separate fixture.
	certServer := httptest.NewTLSServer(nil)
	certServer.Close()
	roots := x509.NewCertPool()
	roots.AddCert(certServer.Certificate())

	for _, version := range []uint16{tls.VersionTLS12, tls.VersionTLS13} {
		t.Run(tls.VersionName(version), func(t *testing.T) {
			// A pipe blocks TLS close_notify as soon as the peer stops reading.
			serverRaw, clientRaw := net.Pipe()
			t.Cleanup(func() {
				_ = serverRaw.Close()
				_ = clientRaw.Close()
			})
			if err := serverRaw.SetDeadline(time.Now().Add(3 * time.Second)); err != nil {
				t.Fatal(err)
			}
			if err := clientRaw.SetDeadline(time.Now().Add(3 * time.Second)); err != nil {
				t.Fatal(err)
			}
			tracked := &streamCloseCountingConn{Conn: serverRaw}
			serverTLS := tls.Server(tracked, &tls.Config{
				Certificates: certServer.TLS.Certificates,
				MinVersion:   version,
				MaxVersion:   version,
			})
			ready := make(chan struct{})
			ctx, shutdown := context.WithCancel(context.Background())
			t.Cleanup(shutdown)
			h := newTestWebSocketHandler(t, layer4.NextHandlerFunc(func(*layer4.Connection, layer4.Handler) error {
				close(ready)
				<-ctx.Done()
				return nil
			}))
			finished := make(chan error, 1)
			go func() {
				buffered := bufio.NewReadWriter(bufio.NewReader(serverTLS), bufio.NewWriter(serverTLS))
				req, err := http.ReadRequest(buffered.Reader)
				if err != nil {
					finished <- err
					return
				}
				state := serverTLS.ConnectionState()
				req.TLS = &state
				writer := &streamPipeResponseWriter{
					ResponseWriter: httptest.NewRecorder(), conn: serverTLS, buffered: buffered,
				}
				// Caddy's recorder implements Hijacker but returns an opaque
				// hijackedConn that hides the TLS connection from the SDK.
				finished <- h.ServeHTTP(caddyhttp.NewResponseRecorder(writer, nil, nil), req, nil)
			}()

			dialer := gorilla.Dialer{
				HandshakeTimeout: 3 * time.Second,
				TLSClientConfig: &tls.Config{
					RootCAs: roots, MinVersion: version, MaxVersion: version,
				},
				NetDialContext: func(context.Context, string, string) (net.Conn, error) {
					return clientRaw, nil
				},
			}
			client, _, err := dialer.Dial("wss://127.0.0.1/tcp", nil)
			if err != nil {
				t.Fatalf("websocket upgrade failed: %v", err)
			}
			select {
			case <-ready:
			case err := <-finished:
				t.Fatalf("ServeHTTP returned before invoking the stream handler: %v", err)
			case <-time.After(3 * time.Second):
				t.Fatal("stream handler was not invoked")
			}

			// Receive the normal WebSocket close without replying or reading
			// further, leaving TLS close_notify blocked until shutdown aborts it.
			client.SetCloseHandler(func(int, string) error { return nil })
			if err := client.SetReadDeadline(time.Now().Add(3 * time.Second)); err != nil {
				t.Fatal(err)
			}
			closeFrame := make(chan error, 1)
			go func() {
				_, _, err := client.ReadMessage()
				closeFrame <- err
			}()
			start := time.Now()
			shutdown()
			select {
			case err := <-finished:
				if err != nil {
					t.Fatalf("ServeHTTP() error = %v", err)
				}
				if elapsed := time.Since(start); elapsed >= 200*time.Millisecond {
					t.Fatalf("WSS stream shutdown took %v, want < 200ms", elapsed)
				} else {
					t.Logf("WSS stream shutdown took %v", elapsed)
				}
			case <-time.After(200 * time.Millisecond):
				t.Fatal("Caddy-wrapped WSS stream shutdown stalled on TLS close_notify")
			}
			if got := tracked.closes.Load(); got != 1 {
				t.Errorf("underlying transport closed %d times, want 1", got)
			}
			select {
			case err := <-closeFrame:
				if !gorilla.IsCloseError(err, gorilla.CloseNormalClosure) {
					t.Errorf("WebSocket close = %v, want normal closure", err)
				}
			case <-time.After(3 * time.Second):
				t.Fatal("peer did not receive the WebSocket close frame")
			}
		})
	}
}

type streamPipeResponseWriter struct {
	http.ResponseWriter
	conn     net.Conn
	buffered *bufio.ReadWriter
}

func (w *streamPipeResponseWriter) Hijack() (net.Conn, *bufio.ReadWriter, error) {
	return w.conn, w.buffered, nil
}

type streamCloseCountingConn struct {
	net.Conn
	closes atomic.Int32
}

func (c *streamCloseCountingConn) Close() error {
	c.closes.Add(1)
	return c.Conn.Close()
}
