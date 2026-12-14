import { lazy, Suspense, useState } from 'react'
import { NavLink, Navigate, Outlet, Route, Routes, useNavigate } from 'react-router-dom'
import { HelpCircle } from 'lucide-react'
import { useAuth } from './auth/AuthContext'
import {
  RequireAdmin,
  RequireAuditor,
  RequireAuth,
  RequireAuthorizer,
  RequireBusiness,
} from './components/RequireAuth'
import { useV4Health } from './hooks/useV4Health'
import { useMockMode } from './hooks/useMockMode'
import LandingPage from './pages/LandingPage'
import CorrectnessPage from './pages/CorrectnessPage'
import CompletenessPage from './pages/CompletenessPage'
import HistoryPage from './pages/HistoryPage'
import SettingsPage from './pages/SettingsPage'
import LoginPage from './pages/LoginPage'
import AdminUsersPage from './pages/AdminUsersPage'
import AuditPage from './pages/AuditPage'
import ApprovalPage from './pages/ApprovalPage'
import AuthorizerAuditPage from './pages/AuthorizerAuditPage'
import OrgManagementPage from './pages/OrgManagementPage'
import './styles/usage-guide.css'

const UsageGuideModal = lazy(() => import('./components/UsageGuideModal'))

/** 受保护的页面外壳：顶栏、MOCK 提示、页脚与嵌套路由出口。 */
function AppShell() {
  const { user, logout } = useAuth()
  const { v4Online } = useV4Health()
  const { mockMode, setMockMode } = useMockMode()
  const navigate = useNavigate()
  const [loggingOut, setLoggingOut] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const isAuditor = user?.is_auditor === true
  const isAuthorizer = user?.is_authorizer === true

  const handleLogout = async () => {
    if (loggingOut) return
    setLoggingOut(true)
    try {
      await logout()
      navigate('/login', { replace: true })
    } finally {
      setLoggingOut(false)
    }
  }

  return (
    <div className={`app${isAuditor ? ' app--audit' : ''}`}>
      {/* Header */}
      <header className={`header${user?.is_admin ? ' header--wide-nav' : ''}`}>
        <div className="header__left">
          <img src="/logo1.png" alt="Logo" className="header__logo-img" />
          <div>
            <div className="header__title">EoICD和软件高层需求一致性智能检查工具(受控)</div>
            <div className="header__subtitle">ICD Tool Platform</div>
          </div>
        </div>

        <nav className="header__nav">
          {isAuditor ? (
            <NavLink
              to="/audit"
              className={({ isActive }) =>
                `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
              }
            >
              审计中心
            </NavLink>
          ) : isAuthorizer ? (
            <>
              <NavLink
                to="/approvals"
                className={({ isActive }) =>
                  `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                }
              >
                授权审批
              </NavLink>
              <NavLink
                to="/authorizer/audit-logs"
                className={({ isActive }) =>
                  `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                }
              >
                审计管理员日志
              </NavLink>
            </>
          ) : (
            <>
              <NavLink
                to="/"
                end
                className={({ isActive }) =>
                  `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                }
              >
                工具入口
              </NavLink>
              <NavLink
                to="/correctness"
                className={({ isActive }) =>
                  `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                }
              >
                正确性分析
              </NavLink>
              <NavLink
                to="/completeness"
                className={({ isActive }) =>
                  `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                }
              >
                完整性分析
              </NavLink>
              <NavLink
                to="/history"
                className={({ isActive }) =>
                  `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                }
              >
                历史结果
              </NavLink>
              {user?.is_admin && (
                <NavLink
                  to="/settings"
                  className={({ isActive }) =>
                    `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                  }
                >
                  模型设置
                </NavLink>
              )}
              {user?.is_admin && (
                <NavLink
                  to="/orgs"
                  className={({ isActive }) =>
                    `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                  }
                >
                  组织机构
                </NavLink>
              )}
              {user?.is_admin && (
                <NavLink
                  to="/admin/users"
                  className={({ isActive }) =>
                    `header__nav-link ${isActive ? 'header__nav-link--active' : ''}`
                  }
                >
                  用户管理
                </NavLink>
              )}
            </>
          )}
        </nav>

        <div className="header__user">
          {!isAuditor && !isAuthorizer && (
            <button
              type="button"
              className="header__help"
              onClick={() => setHelpOpen(true)}
              title="查看使用说明"
              aria-label="查看使用说明"
            >
              <HelpCircle size={16} aria-hidden="true" />
              <span>使用说明</span>
            </button>
          )}
          <span className="header__user-name" title={user?.username}>
            {user?.username}
          </span>
          <button
            type="button"
            className="header__logout"
            onClick={() => void handleLogout()}
            disabled={loggingOut}
          >
            {loggingOut ? '退出中…' : '退出'}
          </button>
        </div>

        <div className="header__status">
          {!isAuditor && !isAuthorizer && (
            <label
              className={`mock-switch ${mockMode ? 'mock-switch--on' : ''}`}
              title="MOCK 模式：模型调用返回模拟数据，用于验证流程本身"
            >
              <input
                type="checkbox"
                checked={mockMode}
                onChange={(e) => setMockMode(e.target.checked)}
              />
              <span>MOCK 模式</span>
            </label>
          )}
          <div className={`status-dot ${!v4Online ? 'status-dot--offline' : ''}`} />
          <span>{!v4Online ? 'V4 服务不可用' : '在线服务'}</span>
        </div>
      </header>

      {!isAuditor && !isAuthorizer && mockMode && (
        <div className="mock-banner">
          MOCK 模式已开启：所有模型调用返回模拟数据，分析结果不可用于验收。正式分析前请关闭。
        </div>
      )}

      {/* Main */}
      <main className={`main ${isAuditor ? 'main--audit' : ''}`}>
        <Outlet />
      </main>

      {/* Footer */}
      <footer className="footer">
        <div className="footer__left">
          <img src="/logo2.jpg" alt="AVIC" className="footer__logo-img" />
          <span className="footer__divider">|</span>
          <span>中航民机机载系统有限公司</span>
        </div>
        <div className="footer__right">
          <span>© 2026 中航民机机载系统有限公司</span>
        </div>
      </footer>

      {helpOpen && (
        <Suspense
          fallback={
            <div className="usage-modal__loading">使用说明加载中…</div>
          }
        >
          <UsageGuideModal onClose={() => setHelpOpen(false)} />
        </Suspense>
      )}
    </div>
  )
}

export default function App() {
  return (
    <Routes>
      {/* 登录页不需要登录 */}
      <Route path="/login" element={<LoginPage />} />

      {/* 其余页面统一登录守卫 */}
      <Route
        element={
          <RequireAuth>
            <AppShell />
          </RequireAuth>
        }
      >
        <Route
          path="/"
          element={
            <RequireBusiness>
              <LandingPage />
            </RequireBusiness>
          }
        />
        <Route
          path="/correctness"
          element={
            <RequireBusiness>
              <CorrectnessPage />
            </RequireBusiness>
          }
        />
        <Route
          path="/completeness"
          element={
            <RequireBusiness>
              <CompletenessPage />
            </RequireBusiness>
          }
        />
        <Route
          path="/history"
          element={
            <RequireBusiness>
              <HistoryPage />
            </RequireBusiness>
          }
        />
        <Route
          path="/settings"
          element={
            <RequireAdmin>
              <SettingsPage />
            </RequireAdmin>
          }
        />
        <Route
          path="/admin/users"
          element={
            <RequireAdmin>
              <AdminUsersPage />
            </RequireAdmin>
          }
        />
        <Route
          path="/orgs"
          element={
            <RequireAdmin>
              <OrgManagementPage />
            </RequireAdmin>
          }
        />
        <Route
          path="/audit"
          element={
            <RequireAuditor>
              <AuditPage />
            </RequireAuditor>
          }
        />
        <Route
          path="/approvals"
          element={
            <RequireAuthorizer>
              <ApprovalPage />
            </RequireAuthorizer>
          }
        />
        <Route
          path="/authorizer/audit-logs"
          element={
            <RequireAuthorizer>
              <AuthorizerAuditPage />
            </RequireAuthorizer>
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}
