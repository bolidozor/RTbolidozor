import { PageHead } from './ui'

const LINKS = [
  ['https://www.bolidozor.cz', 'Bolidozor website'],
  ['http://wiki.bolidozor.cz', 'Bolidozor wiki'],
  ['https://github.com/bolidozor', 'GitHub'],
  ['https://fb.me/bolidozor', 'Facebook'],
]

export default function Contact() {
  return (
    <div className="page">
      <PageHead title="Get in touch">
        Whether you’re looking for more information, want to collaborate, or have any inquiries, we’d love to hear
        from you.
      </PageHead>
      <div className="prose">
        <p>
          Write to <a href="mailto:bolidozor@googlegroups.com">bolidozor@googlegroups.com</a> or join the{' '}
          <a href="https://groups.google.com/forum/#!forum/bolidozor">mailing list</a>.
        </p>
        <h2>Useful links</h2>
        <ul>
          {LINKS.map(([url, label]) => (
            <li key={url}>
              <a href={url}>{label}</a>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
