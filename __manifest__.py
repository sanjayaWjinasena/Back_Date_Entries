{
    'name': 'Jinasena Back Date Entries',
    'version': '17.0.1.0.13',
    'summary': 'Backdate transactions for the opening-balance load, mark them and renumber in date order',
    'description': """
Lets members of the Back Date Entries group set a past date on journal entries, invoices,
payments, sales and purchase orders, transfers, inventory adjustments, scrap, manufacturing
orders and repairs. The date is applied to the business dates, stock moves, valuation layers,
valuation journal entries and the created date. Records are marked Backdated and the records
after them in the same sequence are renumbered into date order.
""",
    'author': 'Jinasena',
    'category': 'Accounting/Accounting',
    'license': 'LGPL-3',
    'depends': [
        'account',
        'stock_account',
        'sale_stock',
        'purchase_stock',
        'mrp',
        'repair',
        'helpdesk',
        'project',
        'Jinasena_Transfer_Order',
    ],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/account_views.xml',
        'views/sale_purchase_views.xml',
        'views/stock_views.xml',
        'views/mrp_repair_views.xml',
        'views/res_company_views.xml',
        'views/helpdesk_transfer_views.xml',
        'views/backdate_wizard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'Jinasena_Back_Date_Entries/static/src/js/backdate_field.js',
        ],
    },
    'installable': True,
    'application': False,
}
