"""Known skills, tools and credentials, plus synonyms.

The validator flags any of these terms that shows up in a tailored CV or cover letter
but nowhere in the master CV. The list does not need to be complete: tailored skills
are also checked one by one against the master CV's Skills section.
"""
from __future__ import annotations

TERMS: list[str] = [
    # languages
    "Python", "JavaScript", "TypeScript", "Java", "C#", "C++", "Go", "Golang", "Rust", "Ruby", "PHP",
    "Kotlin", "Swift", "Dart", "Scala", "Perl", "R", "MATLAB", "Bash", "PowerShell", "SQL", "NoSQL",
    "HTML", "CSS", "Sass", "SCSS", "Tailwind", "Bootstrap", "jQuery", "GraphQL", "REST", "SOAP",
    # frameworks / runtimes
    "React", "React Native", "Next.js", "Vue", "Vue.js", "Nuxt", "Angular", "Svelte", "Node.js",
    "Express", "NestJS", "Django", "Flask", "FastAPI", "Laravel", "Symfony", "CodeIgniter", "Rails",
    "Ruby on Rails", "Spring", "Spring Boot", ".NET", "ASP.NET", "Flutter", "Electron", "Redux",
    # CMS / e-commerce
    "WordPress", "WooCommerce", "Shopify", "Magento", "Drupal", "Joomla", "Wix", "Squarespace",
    "Webflow", "Elementor", "HubSpot", "Salesforce", "Zoho", "Odoo",
    # data / storage
    "MySQL", "PostgreSQL", "SQLite", "MongoDB", "Redis", "Elasticsearch", "Firebase", "Supabase",
    "Oracle", "SQL Server", "DynamoDB", "Snowflake", "BigQuery", "Pandas", "NumPy", "TensorFlow",
    "PyTorch", "scikit-learn", "Power BI", "Tableau", "Looker", "Looker Studio", "Excel", "VBA",
    # cloud / devops
    "AWS", "Azure", "GCP", "Google Cloud", "Docker", "Kubernetes", "Terraform", "Ansible", "Jenkins",
    "GitHub Actions", "GitLab CI", "CI/CD", "Nginx", "Apache", "Linux", "Ubuntu", "Heroku", "Vercel",
    "Netlify", "DigitalOcean", "Cloudflare", "Git", "GitHub", "GitLab", "Bitbucket", "Jira",
    "Confluence", "Trello", "Asana", "Figma", "Adobe XD", "Photoshop", "Illustrator", "Canva",
    "Premiere Pro", "After Effects",
    # IT support
    "Active Directory", "Azure AD", "Entra ID", "Intune", "Microsoft 365", "Office 365", "Exchange",
    "Google Workspace", "ServiceNow", "Zendesk", "Freshdesk", "ITIL", "VMware", "Hyper-V",
    "Windows Server", "macOS", "DNS", "DHCP", "TCP/IP", "VPN", "Cisco", "Fortinet", "SCCM",
    # marketing
    "SEO", "SEM", "PPC", "Google Ads", "Meta Ads", "Facebook Ads", "TikTok Ads", "LinkedIn Ads",
    "Google Analytics", "GA4", "Google Analytics 4", "Google Tag Manager", "Mailchimp", "Klaviyo",
    "Hootsuite", "Semrush", "Ahrefs", "Moz", "Content marketing", "Email marketing",
    "Social media marketing", "Copywriting", "A/B testing", "CRO",
    # certifications
    "CompTIA A+", "CompTIA Network+", "CompTIA Security+", "CCNA", "CCNP", "AWS Certified",
    "Azure Fundamentals", "AZ-900", "PMP", "Scrum Master", "CSM", "ITIL Foundation",
    "Google Ads certification", "HubSpot certification", "Google IT Support",
    "Certified Kubernetes", "CISSP", "CEH",
    # methods
    "Agile", "Scrum", "Kanban", "TDD", "Microservices", "Machine learning", "Data analysis",
]

# Different spellings of the same skill. Keys and values are compared lowercase.
ALIASES: dict[str, list[str]] = {
    "javascript": ["js", "es6", "ecmascript"],
    "typescript": ["ts"],
    "node.js": ["node", "nodejs", "node js"],
    "react": ["react.js", "reactjs"],
    "vue": ["vue.js", "vuejs"],
    "next.js": ["nextjs", "next"],
    "microsoft 365": ["office 365", "m365", "ms 365", "o365", "microsoft office 365"],
    "google analytics 4": ["ga4", "google analytics"],
    "postgresql": ["postgres"],
    "golang": ["go"],
    "c#": ["csharp", "c sharp"],
    "ci/cd": ["cicd", "ci cd"],
    "html": ["html5"],
    "css": ["css3"],
    "meta ads": ["facebook ads"],
    "active directory": ["ad"],
    "amazon web services": ["aws"],
}

# Terms so short or common as words that substring matches would be noise.
AMBIGUOUS = {"r", "go", "rest", "express", "spring", "swift", "excel", "apache", "next", "ad", "ts",
             "moz", "dart", "agile", "looker"}
