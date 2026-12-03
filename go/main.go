package main

import (
	"context"
	"embed"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"

	laravel "go.laravel.com"
	"go.laravel.com/auth"
	"go.laravel.com/cache"
	"go.laravel.com/config"
	"go.laravel.com/console"
	"go.laravel.com/db"
	"go.laravel.com/db/sqlite"
	"go.laravel.com/inertia"
	"go.laravel.com/middleware"
	"go.laravel.com/queue"
	"go.laravel.com/routing"
	"go.laravel.com/schedule"
	"go.laravel.com/web"
	"go.laravel.com/workflow"
)

//go:embed app.html
var views embed.FS

func main() {
	queueConnections := make(map[string]queue.Connection)
	laravel.Run(laravel.Options{
		Configure: func(cfg *config.Config, env *config.Env) {
			url := env.String("GATE_NATS_URL", "")
			if url == "" {
				return
			}
			database := cfg.Queue.Connections["database"]
			if database.Driver == "database" {
				queueConnections["database"] = queue.Connection{
					Driver: &natsQueue{
						database: database,
						url:      url,
						subject:  env.String("GATE_NATS_SUBJECT", "gate.queue.wake"),
						wake:     make(chan struct{}, 1),
					},
					Queue: database.Queue,
				}
			}
		},
		QueueConnections: queueConnections,
		Routes:           laravel.Routes{Web: routes},
		Middleware: func(m *laravel.Middleware, cfg *config.Config) {
			m.Web.Append(auth.Session[User]{})
			m.Web.Append(inertia.Middleware{
				ErrorPage:      "Error",
				EncryptHistory: strings.HasPrefix(cfg.App.URL, "https://"),
				Share: func(r *web.Request) (inertia.Props, error) {
					return inertia.Props{"user": auth.User[User](r)}, nil
				},
			})
		},
		Views:   views,
		Drivers: []db.Driver{sqlite.Driver},
		Migrations: []db.Migration{
			{Name: "2026_12_03_000001_gate", Run: migrate},
			{Name: "2026_12_03_000002_cache", Run: cache.CreateTables},
			{Name: "2026_12_03_000003_queue", Run: queue.CreateTables},
			{Name: "2026_12_03_000004_workflow", Run: workflow.CreateTables},
			{Name: "2026_12_03_114341_index_gate_workflows_by_approval", Run: indexGateWorkflowsByApproval},
		},
		Seeders:   []laravel.Seeder{{Name: "demo", Run: seedDemo}},
		Commands:  []laravel.Command{&reconcileCommand{}, &controlCommand{}},
		Jobs:      []any{controlJob{}},
		Workflows: []any{deployment{}},
		Schedule:  func(_ context.Context, s *schedule.Schedule) { s.Command("workflow:recover").EveryMinute() },
		Ticks: []laravel.Tick{{
			Name: "reconcile-approvals", Every: 100 * time.Millisecond, Immediately: true,
			When: func(host laravel.Host) bool { return host.IsWorker() && os.Getenv("GATE_MANUAL_RELAY") != "true" },
			Run:  reconcile,
		}},
	})
}

func routes(router *routing.Router, _ *config.Config) {
	router.Get("/", func(*web.Request) *web.Response { return web.Text("Gate — deployment approvals") })
	router.Get("/login", loginPage).Name("login")
	router.Post("/login", login).Middleware(middleware.ThrottlePerMinute(12))
	router.Middleware(auth.Authenticate{}).Group(func(router *routing.Router) {
		router.Post("/logout", logout)
		router.Get("/approvals", index).Name("home")
		router.Get("/approvals/new", newApproval)
		router.Post("/approvals", create)
		router.Get("/approvals/{id}", show)
		router.Post("/approvals/{id}/decision", decide)
	})
	router.Fallback(func(*web.Request) *web.Response { return web.Abort(http.StatusNotFound) })
}

type reconcileCommand struct{}

func (*reconcileCommand) Name() string                                      { return "gate:reconcile" }
func (*reconcileCommand) Description() string                               { return "Deliver pending approval starts and decisions" }
func (*reconcileCommand) Run(ctx context.Context, _ *console.Console) error { return reconcile(ctx) }

type controlCommand struct{}

func (*controlCommand) Name() string        { return "gate:proof-control" }
func (*controlCommand) Description() string { return "Enqueue the independent test job" }
func (*controlCommand) Arguments() []laravel.Argument {
	return []laravel.Argument{{Name: "id", Required: true}}
}
func (*controlCommand) Run(ctx context.Context, c *console.Console) error {
	id, err := strconv.ParseInt(c.Args[0], 10, 64)
	if err != nil {
		return err
	}
	_, err = queue.Dispatch(ctx, controlJob{ID: id})
	return err
}

type controlJob struct {
	ID int64 `json:"id"`
}

func (j controlJob) Handle(ctx context.Context) error {
	_, err := db.Exec(ctx, `INSERT INTO proof_checks (id) VALUES (?) ON CONFLICT DO NOTHING`, j.ID)
	return err
}
