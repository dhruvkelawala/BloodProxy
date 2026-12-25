type tally struct {
	t   *testing.T
	n   map[string]int
	bad map[string]int
}

func newTally(t *testing.T) *tally { return &tally{t, map[string]int{}, map[string]int{}} }

func (c *tally) same(what string, in, goSays, bloodSays any) {
	c.n[what]++
	if !reflect.DeepEqual(goSays, bloodSays) {
		if c.bad[what]++; c.bad[what] <= 6 {
			c.t.Errorf("%s(%.600q)\n   go    %#v\n   blood %#v", what, fmt.Sprint(in), goSays, bloodSays)
		}
	}
}

func (c *tally) report() {
	total, bad := 0, 0
	for k, n := range c.n {
		total += n
		bad += c.bad[k]
	}
	c.t.Logf("BLOOD-COMPARE functions %d, inputs %d, differences %d %v %v", len(c.n), total, bad, c.n, c.bad)
}

func pick(r *rand.Rand, xs ...string) string { return xs[r.Intn(len(xs))] }

func soup(r *rand.Rand, max int, bits []string) string {
	s := ""
	for i := r.Intn(max + 1); i > 0; i-- {
		s += bits[r.Intn(len(bits))]
	}
	return s
}

const rounds = 100000
