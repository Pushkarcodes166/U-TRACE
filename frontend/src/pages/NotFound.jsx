import { Link } from 'react-router-dom'

export default function NotFound() {
  return (
    <div className="flex flex-col items-center justify-center py-24 text-center">
      <div className="text-5xl font-bold text-white/10">404</div>
      <h1 className="text-lg font-semibold text-white mt-3">Page not found</h1>
      <p className="hint mt-1.5 max-w-sm">That route does not exist in the U-TRACE console.</p>
      <Link to="/" className="btn-primary mt-5">Back to dashboard</Link>
    </div>
  )
}
