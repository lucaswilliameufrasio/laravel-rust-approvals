package main

import (
	"fmt"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"

	"go.laravel.com/auth"
	"go.laravel.com/config"
	"go.laravel.com/db"
	"go.laravel.com/inertia"
	"go.laravel.com/str"
	"go.laravel.com/validation"
	"go.laravel.com/validation/rule"
	"go.laravel.com/web"
)

var services = []string{"checkout", "catalogo", "notificacoes"}
var environments = []string{"homologacao", "producao"}
var versionPattern = regexp.MustCompile(`^[A-Za-z0-9._+-]+$`)

type credentials struct {
	Email    string `json:"email"`
	Password string `json:"password"`
}

func (f *credentials) Rules() validation.Rules {
	return validation.For(f, rule.Field(&f.Email, rule.Required, rule.Email),
		rule.Field(&f.Password, rule.Required))
}

type submission struct {
	Service       string `json:"service"`
	Version       string `json:"version"`
	Environment   string `json:"environment"`
	Justification string `json:"justification"`
	Key           string `json:"submission_key"`
}

func (f *submission) Rules() validation.Rules {
	return validation.For(f,
		rule.Field(&f.Service, rule.Required, rule.In(services...)),
		rule.Field(&f.Version, rule.Required, rule.Max(64)),
		rule.Field(&f.Environment, rule.Required, rule.In(environments...)),
		rule.Field(&f.Justification, rule.Required, rule.Max(1000)),
		rule.Field(&f.Key, rule.Required, rule.UUID))
}

type decision struct {
	Outcome string `json:"outcome"`
	Reason  string `json:"reason"`
	Key     string `json:"decision_key"`
}

func (f *decision) Rules() validation.Rules {
	return validation.For(f, rule.Field(&f.Outcome, rule.Required, rule.In("approved", "rejected")),
		rule.Field(&f.Reason, rule.Max(1000)), rule.Field(&f.Key, rule.Required, rule.UUID))
}

func loginPage(r *web.Request) *web.Response {
	if auth.Check(r) {
		return web.Redirect("/approvals")
	}
	return inertia.Render("Login", inertia.Props{"demo": config.From(r).App.Env == "local"})
}

func login(r *web.Request) *web.Response {
	form, err := r.Validate[credentials]()
	if err != nil {
		return web.Fail(err)
	}
	if err := auth.Attempt(r, strings.ToLower(form.Email), form.Password, false); err != nil {
		return web.Fail(err)
	}
	return auth.RedirectIntended("/approvals")
}

func logout(r *web.Request) *web.Response {
	if err := auth.Logout(r); err != nil {
		return web.Fail(err)
	}
	inertia.ClearHistory(r)
	return web.Redirect("/login")
}

func index(r *web.Request) *web.Response {
	user := auth.User[User](r)
	query := r.URL.Query()
	var status *string
	sql := `SELECT ` + approvalColumns + ` FROM approval_requests WHERE (requester_id = ? OR approver_id = ?)`
	args := []any{user.ID, user.ID}
	switch value := query.Get("status"); value {
	case "pending", "approved", "rejected", "expired":
		status = &value
		sql += ` AND status = ?`
		args = append(args, value)
	}
	if before, err := strconv.ParseInt(query.Get("before"), 10, 64); err == nil {
		sql += ` AND id < ?`
		args = append(args, before)
	}
	items, err := db.Select[approval](r, sql+` ORDER BY id DESC LIMIT 21`, args...)
	if err != nil {
		return web.Fail(err)
	}
	var next *int64
	if len(items) > 20 {
		items = items[:20]
		next = &items[19].ID
	}
	if items == nil {
		items = []approval{}
	}
	return inertia.Render("Index", inertia.Props{"approvals": items, "status": status, "next": next})
}

func newApproval(r *web.Request) *web.Response {
	hasApprover, err := db.SelectOne[bool](r,
		`SELECT EXISTS (SELECT 1 FROM users WHERE role = 'approver' AND id <> ?)`, auth.User[User](r).ID)
	if err != nil {
		return web.Fail(err)
	}
	return inertia.Render("New", inertia.Props{"services": services, "environments": environments,
		"submission_key": str.UUID(), "has_approver": hasApprover})
}

func create(r *web.Request) *web.Response {
	form, err := r.Validate[submission]()
	if err != nil {
		return web.Fail(err)
	}
	form.Version = strings.TrimSpace(form.Version)
	form.Justification = strings.TrimSpace(form.Justification)
	if !versionPattern.MatchString(form.Version) {
		return web.Invalid("version", "Use apenas letras, números, ponto, hífen, sublinhado ou +.")
	}
	if form.Justification == "" {
		return web.Invalid("justification", "Informe a justificativa da solicitação.")
	}
	id, err := submit(r, auth.User[User](r).ID, form)
	if db.IsNotFound(err) {
		return web.Invalid("service", "Não há outro aprovador elegível para receber a solicitação.")
	}
	if err != nil {
		return web.Fail(err)
	}
	return web.Redirect(approvalPath(id))
}

func approvalPath(id int64) string {
	return fmt.Sprintf("/approvals/%d", id)
}

func visible(r *web.Request) (approval, error) {
	id, err := r.PathInt("id")
	if err != nil {
		return approval{}, err
	}
	user := auth.User[User](r)
	return db.SelectOne[approval](r, `SELECT `+approvalColumns+
		` FROM approval_requests WHERE id = ? AND (requester_id = ? OR approver_id = ?)`, id, user.ID, user.ID)
}

func show(r *web.Request) *web.Response {
	item, err := visible(r)
	if err != nil {
		return web.Fail(err)
	}
	return detail(r, item, false)
}

type detailFacts struct {
	Requester      string
	Approver       string
	DeployedAt     *int64
	WorkflowStatus *string
}

func detail(r *web.Request, item approval, conflict bool) *web.Response {
	facts, err := db.SelectOne[detailFacts](r, `SELECT requester.name AS requester, approver.name AS approver,
		deployed_at, workflow_runs.status AS workflow_status
		FROM approval_requests a JOIN users requester ON requester.id=a.requester_id
		JOIN users approver ON approver.id=a.approver_id
		LEFT JOIN simulated_deploys d ON d.approval_id=a.id
		LEFT JOIN workflow_runs ON workflow_runs.id=a.workflow_id WHERE a.id=?`, item.ID)
	if err != nil {
		return web.Fail(err)
	}
	events, err := db.Select[approvalEvent](r, `SELECT id, actor_id, kind, occurred_at, reason, decision_key
		FROM approval_events WHERE approval_id=? ORDER BY id`, item.ID)
	if err != nil {
		return web.Fail(err)
	}
	response := inertia.Render("Show", inertia.Props{
		"approval": item, "events": events, "requester": facts.Requester, "approver": facts.Approver,
		"deployed_at": facts.DeployedAt, "workflow_status": facts.WorkflowStatus,
		"can_decide": item.canDecide(auth.User[User](r)) && item.Status == "pending" && item.Deadline > time.Now().Unix(),
		"conflict":   conflict, "decision_key": str.UUID(),
	})
	if conflict {
		return response.WithStatus(http.StatusConflict)
	}
	return response
}

func decide(r *web.Request) *web.Response {
	item, err := visible(r)
	if err != nil {
		return web.Fail(err)
	}
	user := auth.User[User](r)
	if !item.canDecide(user) {
		return web.Abort(http.StatusForbidden)
	}
	form, err := r.Validate[decision]()
	if err != nil {
		return web.Fail(err)
	}
	form.Reason = strings.TrimSpace(form.Reason)
	if form.Outcome == "rejected" && form.Reason == "" {
		return web.Invalid("reason", "Informe por que a solicitação foi rejeitada.")
	}
	recorded, err := recordDecision(r, item.ID, user.ID, form)
	if err != nil {
		return web.Fail(err)
	}
	if recorded {
		return web.Redirect(approvalPath(item.ID))
	}
	item, err = visible(r)
	if err != nil {
		return web.Fail(err)
	}
	return detail(r, item, true)
}
