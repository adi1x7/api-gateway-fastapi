import { count, Icon } from '../components/ui'
import type { Plan } from '../types'

export default function Plans({
  plans,
  onCreate,
}: {
  plans: Plan[]
  onCreate: (id: number) => void
}) {
  return (
    <div className="page-stack">
      <div className="plans-intro">
        <span className="eyebrow">ROOM TO BUILD</span>
        <h2>The right limits for your next idea.</h2>
        <p>Choose a plan when you create a key. Each key gets its own independent budget.</p>
      </div>
      <div className="plans-grid">
        {plans.map((plan) => (
          <section className={`plan-card ${plan.name === 'PRO' ? 'featured' : ''}`} key={plan.id}>
            {plan.name === 'PRO' && <span className="plan-ribbon">MORE ROOM TO GROW</span>}
            <span className="square-icon">
              <Icon name={plan.name === 'PRO' ? 'layers' : 'code'} size={26} />
            </span>
            <h2>{plan.name}</h2>
            <p>
              {plan.name === 'FREE'
                ? 'Explore the platform and test your integration.'
                : 'Higher limits for busier integrations.'}
            </p>
            <div className="plan-allowance">
              {count(plan.monthly_quota)}
              <span>requests per month</span>
            </div>
            <ul>
              <li>
                <Icon name="check" size={17} />
                {count(plan.rate_limit_per_min)} requests per minute
              </li>
              <li>
                <Icon name="check" size={17} />
                Independent quota per API key
              </li>
              <li>
                <Icon name="check" size={17} />
                Usage analytics and key revocation
              </li>
            </ul>
            <button
              className={`button full ${plan.name === 'PRO' ? 'primary' : 'secondary'}`}
              onClick={() => onCreate(plan.id)}
            >
              Create {plan.name} key
              <Icon name="arrow" size={17} />
            </button>
          </section>
        ))}
      </div>
      <div className="info-note">
        <Icon name="layers" size={20} />
        <span>
          These are demo subscription plans. No checkout or payment is required, and existing keys
          keep their current plan.
        </span>
      </div>
    </div>
  )
}
