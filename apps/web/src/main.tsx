import { BomTemplateEditor, BomTemplateList } from "./pages/engineering/BomTemplates";
import { installPrintTheme } from "./lib/theme";
import { StrictMode } from "react";
import Branding from "./pages/settings/Branding";
import SurveyChecklist from "./pages/settings/SurveyChecklist";
import Approvals from "./pages/Approvals";
import Approvers from "./pages/settings/Approvers";
import WorkingCalendar from "./pages/settings/WorkingCalendar";
import FeedbackList from "./pages/settings/FeedbackList";
import ProjectTemplates from "./pages/settings/ProjectTemplates";
import ProjectPlan from "./pages/projects/ProjectPlan";
import { ProcurementOrders, ProcurementProjects, ProcurementRequests, ProcurementVendors, ProjectProcurementPage, RequestPage } from "./pages/supply/ProcurementPages";
import OrderDetail from "./pages/supply/OrderDetail";
import VendorDetail from "./pages/supply/VendorDetail";
import { ProcurementBills, ProcurementStock } from "./pages/supply/Receiving";
import { IssueRequestPage, IssueRequests, SiteStockPage, SitesPage, StockControlPage } from "./pages/supply/StockControl";
import { ProjectSolarPage, SolarRecordsPage } from "./pages/supply/Solar";
import { ChallanPage, ChallansPage, DeliveryChallanPrint } from "./pages/supply/Challans";
import { ProcurementItems } from "./pages/supply/ItemMaster";
import { FinanceStockChecks, GoodsReceiptPrint, ProcurementLedger, ProcurementReceipts, ReceiptPage } from "./pages/supply/Registers";
import PurchaseOrderPrint from "./pages/supply/PurchaseOrderPrint";
import { ChangeOrderPage, ChangeOrderPrint } from "./pages/projects/ChangeOrders";
import { ProcurementWorkOrders, WorkOrderPage, WorkOrderPrint } from "./pages/supply/WorkOrders";
import PurchaseApprovals from "./pages/settings/PurchaseApprovals";
import { QuoteList } from "./pages/commercial/CommercialPages";
import QuoteDetail from "./pages/commercial/QuoteDetail";
import TaxInvoice from "./pages/finance/TaxInvoice";
import { FinanceGst } from "./pages/finance/FinanceGst";
import ProformaPrint from "./pages/finance/ProformaPrint";
import { FinanceBilling, FinanceSetupPage } from "./pages/finance/FinanceSetup";
import Proposal from "./pages/commercial/Proposal";
import QuotePolicy from "./pages/settings/QuotePolicy";
import { DesignList, ItemList, SurveyList } from "./pages/engineering/EngineeringPages";
import SurveyDetail from "./pages/engineering/SurveyDetail";
import DesignDetail from "./pages/engineering/DesignDetail";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "@fontsource-variable/schibsted-grotesk";
import "./styles.css";
import AppShell, { RequireAdmin, RequireModule } from "./components/AppShell";
import ChangePassword from "./pages/ChangePassword";
import Users from "./pages/settings/Users";
import UserDetail from "./pages/settings/UserDetail";
import Company from "./pages/settings/Company";
import SalesSetup from "./pages/settings/SalesSetup";
import History from "./pages/settings/History";
import Roles from "./pages/settings/Roles";
import RoleEditor from "./pages/settings/RoleEditor";
import Dashboard from "./pages/Dashboard";
import Landing from "./pages/Landing";
import Login from "./pages/Login";
import { Energy, Planned, Projects } from "./pages/Modules";
import { FinanceBooks, FinanceOverview, FinancePayables, FinanceProfitLoss, FinanceReceivables } from "./pages/finance/FinancePages";
import Insights from "./pages/Insights";
import LeadCapture from "./pages/crm/LeadCapture";
import Leads from "./pages/crm/Leads";
import Pipeline from "./pages/crm/Pipeline";
import Segments from "./pages/crm/Segments";
import LeadDetail from "./pages/crm/LeadDetail";
import OpportunityDetail from "./pages/crm/OpportunityDetail";

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 } } });

installPrintTheme();
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route path="/proposal/:id" element={<Proposal />} />
          <Route path="/tax-invoice/:id" element={<TaxInvoice />} />
          <Route path="/proforma/:id" element={<ProformaPrint />} />
          <Route path="/purchase-order/:id" element={<PurchaseOrderPrint />} />
          <Route path="/delivery-challan/:id" element={<DeliveryChallanPrint />} />
          <Route path="/change-order/:id" element={<ChangeOrderPrint />} />
          <Route path="/work-order/:id" element={<WorkOrderPrint />} />
          <Route path="/goods-receipt/:id" element={<GoodsReceiptPrint />} />
          <Route path="/app" element={<AppShell />}>
            <Route index element={<Dashboard />} />
            <Route path="crm" element={<RequireModule module="acquisition"><Pipeline /></RequireModule>} />
            <Route path="crm/leads" element={<RequireModule module="acquisition"><Leads /></RequireModule>} />
            <Route path="crm/leads/new" element={<RequireModule module="acquisition"><LeadCapture /></RequireModule>} />
            <Route path="crm/leads/:id" element={<RequireModule module="acquisition"><LeadDetail /></RequireModule>} />
            <Route path="crm/opportunities/:id" element={<RequireModule module="acquisition"><OpportunityDetail /></RequireModule>} />
            <Route path="crm/segments" element={<RequireModule module="acquisition"><Segments /></RequireModule>} />
            <Route path="projects" element={<RequireModule module="projects"><Projects /></RequireModule>} />
            <Route path="projects/:code" element={<RequireModule module="projects"><ProjectPlan /></RequireModule>} />
            <Route path="projects/:code/changes/:id" element={<RequireModule module="projects"><ChangeOrderPage /></RequireModule>} />
            <Route path="procurement" element={<RequireModule module="supply"><ProcurementOrders /></RequireModule>} />
            <Route path="procurement/projects" element={<RequireModule module="supply"><ProcurementProjects /></RequireModule>} />
            <Route path="procurement/work-orders" element={<RequireModule module="supply"><ProcurementWorkOrders /></RequireModule>} />
            <Route path="procurement/work-orders/:id" element={<WorkOrderPage />} />
            <Route path="procurement/requests" element={<RequireModule module="supply"><ProcurementRequests /></RequireModule>} />
            <Route path="procurement/vendors" element={<RequireModule module="supply"><ProcurementVendors /></RequireModule>} />
            <Route path="procurement/receipts" element={<RequireModule module="supply"><ProcurementReceipts /></RequireModule>} />
            <Route path="procurement/requests/:id" element={<RequireModule module="supply"><RequestPage /></RequireModule>} />
            <Route path="procurement/receipts/:id" element={<RequireModule module="supply"><ReceiptPage /></RequireModule>} />
            <Route path="procurement/ledger" element={<RequireModule module="supply"><ProcurementLedger /></RequireModule>} />
            <Route path="procurement/items" element={<RequireModule module="supply"><ProcurementItems /></RequireModule>} />
            <Route path="procurement/stock" element={<RequireModule module="supply"><ProcurementStock /></RequireModule>} />
            <Route path="procurement/issue-requests" element={<RequireModule module="supply"><IssueRequests /></RequireModule>} />
            <Route path="procurement/issue-requests/:id" element={<IssueRequestPage />} />
            <Route path="procurement/sites" element={<RequireModule module="supply"><SitesPage /></RequireModule>} />
            <Route path="procurement/sites/:code" element={<SiteStockPage />} />
            <Route path="procurement/challans" element={<RequireModule module="supply"><ChallansPage /></RequireModule>} />
            <Route path="procurement/challans/:id" element={<ChallanPage />} />
            <Route path="procurement/solar" element={<RequireModule module="supply"><SolarRecordsPage /></RequireModule>} />
            <Route path="procurement/sites/:code/solar" element={<ProjectSolarPage />} />
            <Route path="procurement/stock-control" element={<RequireModule module="supply"><StockControlPage /></RequireModule>} />
            <Route path="procurement/bills" element={<RequireModule module="supply"><ProcurementBills /></RequireModule>} />
            <Route path="procurement/vendors/:id" element={<RequireModule module="supply"><VendorDetail /></RequireModule>} />
            <Route path="procurement/projects/:code" element={<RequireModule module="supply"><ProjectProcurementPage /></RequireModule>} />
            <Route path="procurement/orders/:id" element={<RequireModule module="supply"><OrderDetail /></RequireModule>} />
            <Route path="finance" element={<RequireModule module="finance"><FinanceOverview /></RequireModule>} />
            <Route path="finance/receivables" element={<RequireModule module="finance"><FinanceReceivables /></RequireModule>} />
            <Route path="finance/payables" element={<RequireModule module="finance"><FinancePayables /></RequireModule>} />
            <Route path="finance/profit-and-loss" element={<RequireModule module="finance"><FinanceProfitLoss /></RequireModule>} />
            <Route path="finance/books" element={<RequireModule module="finance"><FinanceBooks /></RequireModule>} />
            <Route path="finance/stock-checks" element={<RequireModule module="finance"><FinanceStockChecks /></RequireModule>} />
            <Route path="finance/billing" element={<RequireModule module="finance"><FinanceBilling /></RequireModule>} />
            <Route path="finance/gst" element={<RequireModule module="finance"><FinanceGst /></RequireModule>} />
            <Route path="finance/setup" element={<RequireModule module="finance"><FinanceSetupPage /></RequireModule>} />
            <Route path="engineering" element={<RequireModule module="engineering"><SurveyList /></RequireModule>} />
            <Route path="engineering/designs" element={<RequireModule module="engineering"><DesignList /></RequireModule>} />
            <Route path="engineering/items" element={<RequireModule module="engineering"><ItemList /></RequireModule>} />
            <Route path="engineering/templates" element={<RequireModule module="engineering"><BomTemplateList /></RequireModule>} />
            <Route path="engineering/templates/:id" element={<RequireModule module="engineering"><BomTemplateEditor /></RequireModule>} />
            <Route path="engineering/surveys/:id" element={<RequireModule module="engineering"><SurveyDetail /></RequireModule>} />
            <Route path="engineering/designs/:id" element={<RequireModule module="engineering"><DesignDetail /></RequireModule>} />
            <Route path="insights" element={<Insights />} />
            <Route path="insights/:tab" element={<Insights />} />
            <Route path="approvals" element={<Approvals />} />
            <Route path="settings/branding" element={<RequireAdmin><Branding /></RequireAdmin>} />
            <Route path="settings/checklist" element={<RequireAdmin><SurveyChecklist /></RequireAdmin>} />
            <Route path="settings/approvers" element={<RequireAdmin><Approvers /></RequireAdmin>} />
            <Route path="settings/purchase-approvals" element={<RequireAdmin><PurchaseApprovals /></RequireAdmin>} />
            <Route path="settings/working-calendar" element={<RequireAdmin><WorkingCalendar /></RequireAdmin>} />
            <Route path="settings/feedback" element={<RequireAdmin><FeedbackList /></RequireAdmin>} />
            <Route path="settings/project-templates" element={<RequireAdmin><ProjectTemplates /></RequireAdmin>} />
            <Route path="settings/project-templates/:id" element={<RequireAdmin><ProjectTemplates /></RequireAdmin>} />
            <Route path="energy" element={<RequireModule module="energy"><Energy /></RequireModule>} />
            <Route path="module/:slug" element={<Planned />} />
            <Route path="account" element={<ChangePassword />} />
            <Route path="settings" element={<RequireAdmin><Users /></RequireAdmin>} />
            <Route path="settings/users/:id" element={<RequireAdmin><UserDetail /></RequireAdmin>} />
            <Route path="settings/roles" element={<RequireAdmin><Roles /></RequireAdmin>} />
            <Route path="settings/roles/:key" element={<RequireAdmin><RoleEditor /></RequireAdmin>} />
            <Route path="settings/company" element={<RequireAdmin><Company /></RequireAdmin>} />
            <Route path="settings/sales" element={<RequireAdmin><SalesSetup /></RequireAdmin>} />
            <Route path="settings/quotations" element={<RequireAdmin><QuotePolicy /></RequireAdmin>} />
            <Route path="commercial" element={<RequireModule module="commercial"><QuoteList /></RequireModule>} />
            <Route path="commercial/quotes/:id" element={<RequireModule module="commercial"><QuoteDetail /></RequireModule>} />
            <Route path="settings/history" element={<RequireAdmin><History /></RequireAdmin>} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
